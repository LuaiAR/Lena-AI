package local.lena.mobile

import android.Manifest.permission.*
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.content.*
import android.content.pm.PackageManager
import android.os.Build
import android.provider.*
import android.provider.CalendarContract.*
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.telephony.PhoneNumberUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import kotlinx.coroutines.*
import org.json.JSONObject
import java.time.*
import java.time.format.DateTimeFormatter

private data class Choice(val text:String,val value:String)
private fun Context.numbers(query:String):List<Choice>{
    if(query.matches(Regex("""\+?[0-9]{3,15}""")))return listOf(Choice(query,query))
    val result=linkedMapOf<String,Choice>()
    val uri=Phone.CONTENT_FILTER_URI.buildUpon().appendPath(query).build()
    contentResolver.query(uri,arrayOf(Phone.DISPLAY_NAME,Phone.NUMBER),null,null,Phone.DISPLAY_NAME)?.use{
        while(it.moveToNext() && result.size<10){
            val name=it.getString(0)?:continue
            val raw=it.getString(1)?:continue
            if(!raw.matches(Regex("""\+?[0-9 ()\-.]+""")))continue
            val number=PhoneNumberUtils.normalizeNumber(raw)
            if(number.matches(Regex("""\+?[0-9]{3,15}""")))result[number]=Choice(name+" · "+raw,number)
        }
    }
    return result.values.toList()
}
private fun Context.agenda(day:LocalDate):String{
    val zone=ZoneId.systemDefault()
    val from=day.atStartOfDay(zone).toInstant().toEpochMilli()
    val until=day.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli()
    val rows=mutableListOf<String>()
    Instances.query(contentResolver,arrayOf(Instances.BEGIN,Instances.TITLE,Instances.ALL_DAY),from,until)?.use{
        while(it.moveToNext() && rows.size<15){
            if(it.getLong(0)>=until)continue
            val time=if(it.getInt(2)==1)"All day" else Instant.ofEpochMilli(it.getLong(0))
                .atZone(zone).format(DateTimeFormatter.ofPattern("HH:mm"))
            rows.add(time+" · "+(it.getString(1)?:"Busy").take(100))
        }
    }
    return day.toString()+"\n"+rows.joinToString("\n").ifBlank{"No events found"}
}
private fun Context.calendars():List<Choice>{
    val items=mutableListOf<Choice>()
    contentResolver.query(Calendars.CONTENT_URI,arrayOf(Calendars._ID,Calendars.CALENDAR_DISPLAY_NAME,Calendars.ACCOUNT_NAME),
        "visible=1 AND calendar_access_level>=?",arrayOf(Calendars.CAL_ACCESS_CONTRIBUTOR.toString()),null)?.use{
        while(it.moveToNext())items.add(Choice(it.getString(1)+" · "+it.getString(2),it.getLong(0).toString()))
    }
    return items
}
private fun Context.insertEvent(id:Long,start:ZonedDateTime,title:String,length:Long):String{
    require(start.toInstant().isAfter(Instant.now()) && length in 1..720)
    val values=ContentValues().apply{
        put(Events.CALENDAR_ID,id)
        put(Events.TITLE,title)
        put(Events.DTSTART,start.toInstant().toEpochMilli())
        put(Events.DTEND,start.plusMinutes(length).toInstant().toEpochMilli())
        put(Events.EVENT_TIMEZONE,start.zone.id)
    }
    checkNotNull(contentResolver.insert(Events.CONTENT_URI,values))
    return "Saved "+title+" · "+start.format(DateTimeFormatter.ofPattern("EEE d MMM, HH:mm"))
}

@SuppressLint("MissingPermission")
@Composable fun Handset(command:JSONObject,onArea:(String,String)->Unit,finish:(String)->Unit){
    val context=LocalContext.current
    val kind=command.getString("kind")
    val query=command.optString("query")
    val day=remember{LocalDate.now().plusDays(if(command.optString("day")=="tomorrow")1 else 0)}
    val scope=rememberCoroutineScope()
    var choices by remember{mutableStateOf(listOf<Choice>())}
    var heading by remember{mutableStateOf("")}
    var confirmed by remember{mutableStateOf<Choice?>(null)}
    var pending by remember{mutableStateOf(false)}
    var granted by remember{mutableStateOf(false)}
    fun runIntent(intent:Intent,message:String){
        try{context.startActivity(intent);finish(message)}
        catch(_:ActivityNotFoundException){finish("No app handles this action.")}
        catch(_:SecurityException){finish("Android declined this action.")}
    }
    val allow=rememberLauncherForActivityResult(RequestMultiplePermissions()){results->
        if(results.values.all{it})granted=true else finish("Permission declined. No action taken.")
    }
    val bluetooth=rememberLauncherForActivityResult(StartActivityForResult()){
        finish(if(context.getSystemService(BluetoothManager::class.java).adapter?.isEnabled==true)
            "Bluetooth is on." else "Bluetooth stayed off.")
    }
    val callPermission=rememberLauncherForActivityResult(RequestPermission()){allowed->
        val number=confirmed?.value
        if(allowed && number!=null)runIntent(Intent(Intent.ACTION_CALL,"tel:$number".toUri()),"Call requested.")
        else finish("Call cancelled.")
    }
    LaunchedEffect(Unit){
        val permissions=when(kind){
            "photo","selfie"->listOf(CAMERA)
            "lookup","call","dial"->if(query.matches(Regex("""\+?[0-9]{3,15}""")))emptyList() else listOf(READ_CONTACTS)
            "agenda"->listOf(READ_CALENDAR)
            "event"->listOf(READ_CALENDAR,WRITE_CALENDAR)
            "bt","paired","btOn","btOff"->if(Build.VERSION.SDK_INT>=31)listOf(BLUETOOTH_CONNECT) else emptyList()
            else->emptyList()
        }.filter{ContextCompat.checkSelfPermission(context,it)!=PackageManager.PERMISSION_GRANTED}
        if(permissions.isEmpty())granted=true else allow.launch(permissions.toTypedArray())
    }
    if(!granted)return
    if(kind=="locate" && command.has("locationSpeech")){
        LocationPanel(true,onArea)
        return
    }
    if(kind=="locate"){
        AlertDialog(onDismissRequest={finish("Location cancelled.")},title={Text("Current position")},
            text={LocationPanel(true)},confirmButton={TextButton({finish("Location closed.")}){Text("Close")}})
        return
    }
    if(kind=="photo" || kind=="selfie"){TimedPhoto(kind=="selfie",finish);return}
    fun eventStart():ZonedDateTime{
        val time=day.atTime(command.getInt("hour"),command.getInt("minute"))
        val zone=ZoneId.systemDefault()
        require(zone.rules.getValidOffsets(time).size==1)
        return time.atZone(zone)
    }
    fun dial(number:String)=runIntent(Intent(Intent.ACTION_DIAL,"tel:$number".toUri()),"Number loaded in dialer.")
    LaunchedEffect(Unit){
        try{
            when(kind){
                "mapSearch"->{
                    require(query.isNotBlank() && query.length<=90)
                    val uri="geo:0,0?q=".plus(android.net.Uri.encode(query)).toUri()
                    runIntent(Intent(Intent.ACTION_VIEW,uri),"Searching Maps for "+query+".")
                }
                "needDay"->finish("Which day, today or tomorrow?")
                "needDuration"->finish("How long should the timer run?")
                "wifi"->runIntent(Intent(Settings.ACTION_WIFI_SETTINGS),"Network settings opened.")
                "sms","share"->{
                    require(query.isNotBlank() && query.length<=90)
                    heading=query
                    choices=listOf(Choice(if(kind=="sms")"Prepare SMS" else "Choose sharing app",query))
                }
                "camera"->runIntent(Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA),"Camera opened.")
                "gallery"->runIntent(Intent(Intent.ACTION_PICK,MediaStore.Images.Media.EXTERNAL_CONTENT_URI),"Gallery opened.")
                "video"->runIntent(Intent(MediaStore.INTENT_ACTION_VIDEO_CAMERA),"Video camera opened.")
                "dialer"->runIntent(Intent(Intent.ACTION_DIAL),"Dialer opened.")
                "contacts"->runIntent(Intent(Intent.ACTION_VIEW,ContactsContract.Contacts.CONTENT_URI),"Contacts opened.")
                "calendar"->runIntent(Intent(Intent.ACTION_VIEW,("content://com.android.calendar/time/"+System.currentTimeMillis()).toUri()),"Calendar opened.")
                "alarms"->runIntent(Intent(AlarmClock.ACTION_SHOW_ALARMS),"Alarms opened.")
                "btSettings"->runIntent(Intent(Settings.ACTION_BLUETOOTH_SETTINGS),"Bluetooth settings opened.")
                "bt","paired","btOn","btOff"->{
                    val adapter=context.getSystemService(BluetoothManager::class.java).adapter
                    when{
                        adapter==null->finish("Bluetooth unavailable.")
                        kind=="btOn" && !adapter.isEnabled->bluetooth.launch(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE))
                        !adapter.isEnabled->finish("Bluetooth is off.")
                        kind=="btOff"->runIntent(Intent(Settings.ACTION_BLUETOOTH_SETTINGS),"Android requires you to switch Bluetooth off.")
                        kind=="paired"->finish(adapter.bondedDevices.map{it.name?:"Unnamed device"}.sorted().take(30).joinToString("\n").ifEmpty{"No paired devices."})
                        else->finish("Bluetooth is on.")
                    }
                }
                "lookup","dial","call"->{
                    val found=withContext(Dispatchers.IO){context.numbers(query)}
                    when{
                        found.isEmpty()->finish("No matching phone numbers.")
                        kind=="lookup"->finish(found.joinToString("\n"){it.text})
                        kind=="dial" && found.size==1->dial(found.first().value)
                        else->{heading=if(kind=="call")"Confirm call" else "Choose number";choices=found}
                    }
                }
                "agenda"->finish(withContext(Dispatchers.IO){context.agenda(day)})
                "event"->{
                    val start=eventStart()
                    if(start.isBefore(ZonedDateTime.now())){finish("That time has passed.");return@LaunchedEffect}
                    heading=command.getString("title")+" · "+start.format(DateTimeFormatter.ofPattern("EEE d MMM, HH:mm"))+
                        " · "+command.getInt("minutes")+" min"
                    choices=withContext(Dispatchers.IO){context.calendars()}
                    if(choices.isEmpty())finish("No writable calendar found.")
                }
                "alarm"->{
                    val hour=command.getInt("hour")
                    val minute=command.getInt("minute")
                    val time=LocalTime.of(hour,minute)
                    runIntent(Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR,hour)
                        .putExtra(AlarmClock.EXTRA_MINUTES,minute).putExtra(AlarmClock.EXTRA_SKIP_UI,true),
                        "Requested alarm for "+time+".")
                }
                "timer"->{
                    val seconds=command.getInt("seconds")
                    require(seconds in 1..86400)
                    runIntent(Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH,seconds)
                        .putExtra(AlarmClock.EXTRA_SKIP_UI,true),"Requested a "+seconds+" second timer.")
                }
                "needTime"->finish("What time? Include AM or PM, or use 24-hour time.")
                else->finish("Unknown phone action.")
            }
        }catch(e:CancellationException){throw e}
        catch(_:Exception){finish("Android could not complete this request.")}
    }
    if(choices.isNotEmpty())AlertDialog(onDismissRequest={if(!pending)finish("Cancelled.")},
        title={Text(heading)},text={Column(Modifier.verticalScroll(rememberScrollState())){
            for(item in choices)OutlinedButton(enabled=!pending,onClick={
                pending=true
                when(kind){
                    "event"->scope.launch{
                        val start=eventStart()
                        val result=withContext(Dispatchers.IO){
                            runCatching{context.insertEvent(item.value.toLong(),start,command.getString("title"),command.getLong("minutes"))}
                                .getOrDefault("Could not save event.")
                        }
                        finish(result)
                    }
                    "sms"->runIntent(Intent(Intent.ACTION_SENDTO,"smsto:".toUri())
                        .putExtra("sms_body",item.value),"SMS draft opened.")
                    "share"->runIntent(Intent.createChooser(Intent(Intent.ACTION_SEND)
                        .setType("text/plain").putExtra(Intent.EXTRA_TEXT,item.value),"Choose sharing app"),"Sharing options opened.")
                    "dial"->dial(item.value)
                    "call"->{confirmed=item;callPermission.launch(CALL_PHONE)}
                }
            }){Text((when(kind){"event"->"Save to ";"call"->"Call ";"dial"->"Dial ";else->""})+item.text)}
        }},confirmButton={TextButton({finish("Cancelled.")},enabled=!pending){Text("Cancel")}})
}
