package local.lena.mobile

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.*
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.core.content.edit
import androidx.core.net.toUri
import org.json.JSONObject

class MainActivity:ComponentActivity(){
    private val prefs by lazy{getSharedPreferences("lena",MODE_PRIVATE)}
    private var status by mutableStateOf("Disconnected")
    private var sharedBrain by mutableStateOf(false)
    private var grants by mutableStateOf(setOf<String>())
    private var volumeShortcut by mutableStateOf(false)
    private var device by mutableStateOf("")
    private var transcript by mutableStateOf("")
    private var panel by mutableStateOf("")
    private var listening by mutableStateOf(false)
    private var requestConnect by mutableStateOf(false)
    private var draft by mutableStateOf("")
    private var draftFor by mutableStateOf("")
    private var generating by mutableStateOf(false)
    private var active by mutableStateOf(false)
    private var progressReport by mutableStateOf("")
    private var notificationPage by mutableStateOf("")
    private var recordedToken:String?=null
    private var voiceRequest by mutableStateOf(false)
    private var retries=0
    private val handler=Handler(Looper.getMainLooper())
    private val client=Companion(refused={runOnUiThread{if(active)accessRefused()}}){obj->runOnUiThread{if(active)receive(obj)}}
    private var placeUntil=0L
    private fun consumePlaceReply():Boolean{
        val pending=SystemClock.elapsedRealtime()<placeUntil
        placeUntil=0L
        return pending
    }
    private var ticketForAction=""
    private var action by mutableStateOf<JSONObject?>(null)
    private fun newTurn():String{
        ticketForAction=java.util.UUID.randomUUID().toString()
        return ticketForAction
    }
    private var hands by mutableStateOf(false)
    private var busy by mutableStateOf(false)
    private var talking by mutableStateOf(false)
    private var power by mutableFloatStateOf(0f)
    private var library by mutableStateOf(JSONObject())
    private var desk by mutableStateOf(JSONObject())
    private var releaseDraft by mutableStateOf<JSONObject?>(null)
    private var tasks by mutableStateOf(org.json.JSONArray())
    private var alerts by mutableStateOf(false)
    private var pendingAuto=false
    private var pendingHands=false
    private val speech=Speech({frame->client.send("voice",frame)},{v->runOnUiThread{if(active)power=v}}){sent->
        runOnUiThread{
            if(active && listening){
                listening=false;busy=sent;power=0f
                if(!sent){hands=false;panel="Microphone unavailable or no speech captured"}
            }
        }
    }
    private val permission=registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()){
        if(it && active)listen(pendingAuto,pendingHands) else panel="Allow microphone access to talk"
    }
    private val notifications=registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()){
        configureAlerts(it && "tasks" in grants)
        if(!it)panel="Allow notifications in Android settings"
    }
    private fun configureAlerts(on:Boolean){
        TaskAlerts.enable(this,on)
        alerts=prefs.getBoolean("alerts",false)
    }
    private fun listen(auto:Boolean,keepHands:Boolean=auto){
        if(!active || "voice" !in grants || listening || busy)return
        if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED){
            pendingAuto=auto;pendingHands=keepHands;permission.launch(Manifest.permission.RECORD_AUDIO);return
        }
        panel="";hands=keepHands;listening=true;speech.start(auto,newTurn(),consumePlaceReply(),auto && !keepHands)
    }
    private fun silence(){
        placeUntil=0L;ticketForAction="";action=null
        hands=false;listening=false;busy=false;talking=false;power=0f;speech.stop()
    }
    private fun interrupt(){
        voiceRequest=false;silence();client.disconnect();grants=emptySet()
        prefs.getString("endpoint",null)?.let{connect(it)}
    }
    private fun accessRefused(){
        handler.removeCallbacksAndMessages(null)
        voiceRequest=false;silence()
        configureAlerts(false)
        prefs.edit{remove("endpoint");remove("tailnet");remove("handoffs")}
        generating=false;retries=0;grants=emptySet();library=JSONObject();tasks=org.json.JSONArray();desk=JSONObject();releaseDraft=null
        device="";draft="";draftFor="";document="";ticket=""
        transcript="";status="Disconnected"
        panel="Access revoked. Pair again with a new invitation from your PC."
        requestConnect=true
    }
    private fun refresh(){
        if("review_posts" in grants)client.send("review_posts",JSONObject().put("action","list"))
        if("sync" in grants)client.send("sync")
        if("tasks" in grants)client.send("tasks",JSONObject().put("updates",true))
    }
    private var document by mutableStateOf("")
    private var ticket by mutableStateOf("")
    private val pickText=registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.OpenDocument()){ uri->
        if(uri!=null)Thread{
            val selected=runCatching{
                val data=contentResolver.openInputStream(uri)!!.use{stream->
                    val bytes=java.io.ByteArrayOutputStream()
                    val b=ByteArray(4096)
                    while(true){val size=stream.read(b);if(size<0)break;bytes.write(b,0,size);require(bytes.size()<=24000)}
                    bytes.toByteArray()
                }
                data.decodeToString(throwOnInvalidSequence=true)
            }.getOrNull()
            runOnUiThread{document=selected?:"";panel=if(selected==null)"Choose UTF-8 text under 24 KB" else "Review before sharing. Exclude personal data and secrets."}
        }.start()
    }
    private val saveText=registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.CreateDocument("text/plain")){ uri->
        val approved=document
        if(uri!=null)Thread{
            val ok=runCatching{contentResolver.openOutputStream(uri)!!.use{it.write(approved.toByteArray())}}.isSuccess
            runOnUiThread{panel=if(ok)"Saved" else "Save failed"}
        }.start()
    }
    private var endpoint=""

    private fun connect(code:String){
        status="Connecting"
        endpoint=code.substringBeforeLast('|',code).let{if(code.count{it=='|'}==2)it else code}
        try{client.connect(code,if(code==prefs.getString("endpoint",null))prefs.getString("tailnet",null) else null)}catch(e:Exception){status="Invalid private endpoint or pin"}
    }
    private fun receive(o:JSONObject){
        when{
            o.has("ready")->{
                prefs.edit {
                    putString("endpoint",endpoint)
                    if(o.has("tailnet")) putString("tailnet",o.getString("tailnet")) else remove("tailnet")
                }
                device=o.getString("device")
                sharedBrain=o.optBoolean("sharedBrain",false)
                val list=o.getJSONArray("ready")
                progressReport=""
                grants=(0 until list.length()).map{list.getString(it)}.toSet()
                status="Connected"
                retries=0
                if("tasks" !in grants && alerts)configureAlerts(false)
                refresh()
            }
            o.has("offline")->{
                generating=false;grants=emptySet()
                status="Disconnected"
                silence();library=JSONObject();tasks=org.json.JSONArray();desk=JSONObject();releaseDraft=null
                if(endpoint==prefs.getString("endpoint",null)){
                    val delay=1500L shl minOf(5,retries)
                    retries=minOf(5,retries+1)
                    handler.postDelayed({if(active && status=="Disconnected" && prefs.contains("endpoint"))connect(endpoint)},delay)
                }
            }
            o.has("library")->library=o.getJSONObject("library")
            o.has("autonomy") && "autonomy" in grants->progressReport=o.optString("autonomy")
            o.has("assistant")->{
                desk=o.getJSONObject("assistant")
                desk.optJSONObject("handoff")?.let{releaseDraft=it}
                if(alerts)checkReviews(this,desk)
            }
            o.has("updates")->tasks=o.getJSONArray("updates")
            o.has("done")->speech.drain{runOnUiThread{
                if(active && busy){
                    if(o.optBoolean("placeQuestion"))placeUntil=SystemClock.elapsedRealtime()+60000
                    if(o.has("placeQuestion") && !o.optBoolean("placeQuestion"))hands=false
                    ticketForAction="";busy=false;talking=false;power=0f
                    refresh()
                    if(hands)handler.postDelayed({if(hands)listen(true)},280)
                }
            }}
            o.has("phoneAction")->{
                if(busy && ticketForAction.isNotEmpty() && o.optString("phoneAction")==ticketForAction &&
                    lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)){
                    ticketForAction=""
                    action=o.optJSONObject("command")
                    if(action?.has("locationSpeech")!=true)hands=false
                }
            }
            o.has("heard")->transcript+="\nYou · "+o.getString("heard")+"\nLena · "
            o.has("draft")->draft=(draft+o.getString("draft")).take(6000)
            o.has("draftDone")->generating=false
            o.has("delta")->transcript=(transcript+o.getString("delta")).takeLast(10000)
            o.has("audio") && busy->{talking=true;speech.play(o)}
            o.has("document")->{
                val doc=o.getJSONObject("document")
                ticket=doc.getString("ticket")
                if(doc.has("text"))document=doc.getString("text")
                panel=if(doc.optBoolean("duplicate"))"Already received" else "Transfer verified"
            }
            o.has("panel")->panel=panelText(o.get("panel"))
            o.has("error")->{
                silence();generating=false;panel=o.getString("error")
            }
            o.has("approval_id")->{
                val approvalId=o.getString("approval_id")
                val approvalAction=o.optString("action","Unknown tool")
                val description=o.optString("description","")
                if(lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)){
                    android.app.AlertDialog.Builder(this)
                        .setTitle("Lena Tool Approval")
                        .setMessage("Execute: $approvalAction\n\n$description")
                        .setPositiveButton("Allow"){_,_->
                            client.send("approve",JSONObject().put("id",approvalId))
                        }
                        .setNegativeButton("Deny"){_,_->
                            client.send("reject",JSONObject().put("id",approvalId))
                        }
                        .show()
                }
            }
        }
    }
    override fun onStart(){
        super.onStart();active=true;
        volumeShortcut=VolumeLenaService.isEnabled(this)
        alerts=prefs.getBoolean("alerts",false)
        if(alerts && getSystemService(android.app.job.JobScheduler::class.java).getPendingJob(TaskAlerts.JOB)==null)configureAlerts(true)
        prefs.getString("endpoint",null)?.let{connect(it)}
    }
    override fun onStop(){
        recordedToken=null;generating=false;active=false;voiceRequest=false;handler.removeCallbacksAndMessages(null)
        silence();library=JSONObject();tasks=org.json.JSONArray();desk=JSONObject();releaseDraft=null
        client.disconnect();grants=emptySet();progressReport="";status="Disconnected"
        super.onStop()
    }
    private fun acceptShortcut(source:Intent){
        val captured=source.getStringExtra(PendingVoice.EXTRA)
        source.removeExtra(PendingVoice.EXTRA)
        if(captured!=null || VolumeLenaService.consume(this,source)){
            recordedToken=captured
            voiceRequest=true
        }
    }
    private fun sendRecorded(token:String){
        val frames=PendingVoice.take(token)
        val guard=getSystemService(android.app.KeyguardManager::class.java)
        if(frames.isNullOrEmpty() || !frames.last().optBoolean("end") ||
            guard.isDeviceLocked || guard.isKeyguardLocked || !active || "voice" !in grants){
            panel="Voice request expired. Please try again."
            return
        }
        frames.last().put("phoneAction",newTurn())
        busy=true
        if(!frames.all{client.send("voice",it)}){
            silence()
            panel="Could not send voice command. Please reconnect."
        }
    }
    override fun onNewIntent(intent:Intent){
        super.onNewIntent(intent)
        setIntent(intent)
        notificationPage=when {
            intent.getBooleanExtra("reviews",false)->"Drafts"
            intent.getBooleanExtra("tasks",false)->"Library"
            else->""
        }
        acceptShortcut(intent)
    }
    override fun onDestroy(){speech.close();super.onDestroy()}
    override fun onCreate(savedInstanceState:Bundle?){
        super.onCreate(savedInstanceState)
        acceptShortcut(intent)
        enableEdgeToEdge(
            statusBarStyle=SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle=SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        )
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        setContent{
            LenaTheme{
                Box(Modifier.fillMaxSize()){
                    AmbientBackground()
                    Desk()
                }
            }
        }
    }

    @Composable private fun Desk(){
        var tab by rememberSaveable{mutableStateOf(if(intent.getBooleanExtra("reviews",false))"Drafts" else if(intent.getBooleanExtra("tasks",false))"Library" else if(prefs.contains("endpoint"))"Talk" else "Connect")}
        var libraryPage by rememberSaveable{
            mutableStateOf(if(intent.getBooleanExtra("tasks",false))"Tasks" else "Recent")
        }
        var openGallery by remember{mutableStateOf(false)}
        var brief by remember{mutableStateOf("")}
        var code by remember{mutableStateOf("")}
        var text by remember{mutableStateOf("")}
        var platform by remember{mutableStateOf("Email")}
        var moreOpen by remember{mutableStateOf(false)}
        var enabled by remember{mutableStateOf(getSharedPreferences("sources",MODE_PRIVATE).all.filterValues{it==true}.keys.toSet())}
        fun go(next:String){
            if(tab=="Talk" && next!=tab && (listening||busy||hands||action!=null))interrupt()
            if(next!="Talk")placeUntil=0L
            tab=next;panel=""
        }
        LaunchedEffect(notificationPage){
            if(notificationPage.isNotEmpty()){
                moreOpen=false
                if(notificationPage=="Library")libraryPage="Tasks"
                go(notificationPage)
                notificationPage=""
            }
        }
        LaunchedEffect(voiceRequest,active,tab,status,grants,listening,busy,talking,hands,action){
            if(!voiceRequest || !active)return@LaunchedEffect
            if(tab!="Talk"){
                moreOpen=false
                go("Talk")
                return@LaunchedEffect
            }
            if(status=="Connected"){
                if("voice" !in grants){
                    panel="Voice access is not granted for this phone."
                    voiceRequest=false
                    return@LaunchedEffect
                }
                val captured=recordedToken
                recordedToken=null
                if(captured!=null){
                    voiceRequest=false
                    silence()
                    sendRecorded(captured)
                    return@LaunchedEffect
                }
                if(listening){
                    voiceRequest=false
                    return@LaunchedEffect
                }
                if(busy||talking||hands||action!=null)silence()
                voiceRequest=false
                if(!getSystemService(android.app.KeyguardManager::class.java).isDeviceLocked)listen(true,false)
                return@LaunchedEffect
            }
            if(status=="Disconnected" && !prefs.contains("endpoint")){
                voiceRequest=false
                go("Connect")
                panel="Pair with your desktop to use the Volume Down shortcut."
                return@LaunchedEffect
            }
            kotlinx.coroutines.delay(12000)
            if(voiceRequest){
                voiceRequest=false
                panel="Volume shortcut could not reach your desktop. Double-press again when connected."
            }
        }
        LaunchedEffect(requestConnect){
            if(requestConnect){
                if(tab=="Talk" && (listening||busy||hands||action!=null))interrupt()
                transcript="";text="";draft="";brief="";document="";ticket=""
                tab="Connect";moreOpen=false;code="";requestConnect=false
            }
        }
        LaunchedEffect(tab,status){
            if(tab=="Cards" && status=="Connected" && sharedBrain && "sync" in grants){
                while(true){client.send("sync");kotlinx.coroutines.delay(15000)}
            }
            if(tab=="Library" && status=="Connected"){
                while(true){refresh();kotlinx.coroutines.delay(30000)}
            }
        }
        Box(Modifier.fillMaxSize().safeDrawingPadding().imePadding()){
            Column(Modifier.fillMaxSize()){
                if(tab=="Talk"){
                    AssistantTopBar(if(status=="Connected" && sharedBrain)"Shared brain" else status,{go("Connect")}){moreOpen=true}
                    AssistantHome(
                        modifier=Modifier.weight(1f),
                        transcript=transcript,
                        text=text,
                        editText={text=it},
                        grants=grants,
                        listening=listening,
                        busy=busy,
                        talking=talking,
                        hands=hands,
                        power=power,
                        panel=panel,
                        onOrb={
                            when{
                                listening->speech.finish()
                                busy||talking||hands->interrupt()
                                "voice" !in grants->panel=if(status=="Connected")"Voice access is not granted for this phone." else "Connect to your paired desktop to talk."
                                else->listen(false)
                            }
                        },
                        onHands={
                            if("voice" !in grants)panel=if(status=="Connected")"Voice access is not granted for this phone." else "Connect to your paired desktop to talk."
                            else listen(true)
                        },
                        onStop={interrupt()},
                        onClear={placeUntil=0L;action=null;transcript="";panel="";text=""}
                    ){
                        val sent=client.send("chat",JSONObject().put("text",text).put("phoneAction",newTurn()).put("spokenLocation","voice" in grants).put("placeReply",consumePlaceReply()))
                        if(sent){
                            busy=true;panel="";transcript=(transcript+"\nYou · $text\nLena · ").takeLast(10000);text=""
                        }else panel="Could not send. Check the connection."
                    }
                }else{
                    PanelTopBar(
                        title=panelTitle(tab),
                        subtitle=panelSubtitle(tab),
                        status=status,
                        onBack={go("Talk")},
                        onStatus={go("Connect")}
                    )
                    Column(
                        Modifier.weight(1f).fillMaxWidth()
                            .verticalScroll(rememberScrollState())
                            .padding(horizontal=16.dp,vertical=6.dp),
                        verticalArrangement=Arrangement.spacedBy(12.dp)
                    ){
                        if(panel.isNotEmpty())Banner(panel)
                        when(tab){
                            "Cards"->{
                                if(status!="Connected" || !sharedBrain || "sync" !in grants){
                                    Banner("Connect to your PC with Shared brain and Sync enabled.")
                                }else{
                                    val deck=library.optJSONArray("deck")
                                    GlassCard{
                                        Text("Neural Core cards",style=MaterialTheme.typography.titleLarge)
                                        Text("Ask Lena in Talk to design a card. Review it on your PC. This view refreshes every 15 seconds.",color=LenaMuted)
                                        PillButton("Talk to Lena",{go("Talk")},Modifier.fillMaxWidth(),leading=Glyph.Mic)
                                    }
                                    library.optJSONObject("neural")?.optJSONArray("addons")?.let { list ->
                                        for(i in 0 until list.length()){
                                            val item=list.getJSONObject(i)
                                            if(item.optString("kind")=="Application")GlassCard{
                                                Text(if(item.optString("name")=="bilawalsidhu/gods-eye-view")"God’s Eye View" else item.optString("name"),style=MaterialTheme.typography.titleMedium)
                                                InfoRow("PC card",if(item.optBoolean("running"))"Running" else if(item.optBoolean("enabled"))"Ready" else "Disabled")
                                                Text("Use Talk to fly to a city, follow a satellite or map the news. The globe opens on your PC. Approve launches there.",color=LenaMuted)
                                                val globe = library.optJSONObject("neural")?.optString("globe").orEmpty()
                                                if(globe.isNotBlank()) InfoRow("Last globe action",globe)
                                                PillButton("Talk about the globe",{go("Talk")},Modifier.fillMaxWidth(),leading=Glyph.Mic)
                                            }
                                        }
                                    }
                                    if(deck!=null)for(i in 0 until deck.length()){
                                        val entry=deck.getJSONObject(i)
                                        val items=entry.getJSONArray("items")
                                        val values=entry.getJSONArray("values")
                                        GlassCard{
                                            Text(entry.getString("title"),style=MaterialTheme.typography.titleMedium)
                                            for(j in 0 until items.length()){
                                                val label=items.getString(j)
                                                when(entry.getString("kind")){
                                                    "note" -> Text(label)
                                                    "checklist" -> Text((if(values.optInt(j)==1)"✓  " else "○  ")+label)
                                                    else -> InfoRow(label.replace('_',' '),values.optString(j))
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                            "Connect"->{
                                val saved=prefs.contains("endpoint")
                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.Link,if(status=="Connected")LenaMint else LenaViolet,46.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column{
                                            Text(
                                                if(grants.isNotEmpty())"Desktop connection"
                                                else if(saved && status!="Connected")"Reconnect to your desktop"
                                                else "Pair with your desktop",
                                                style=MaterialTheme.typography.titleLarge
                                            )
                                            Text(
                                                if(status=="Connected")"Connected over your private network."
                                                else if(saved)"Desktop Lena is not reachable yet on your private network."
                                                else "Enter the one-time invitation shown by Lena on your private network.",
                                                color=LenaMuted,style=MaterialTheme.typography.bodySmall
                                            )
                                        }
                                    }
                                    if(saved && status!="Connected"){
                                        PillButton("Reconnect now",{
                                            handler.removeCallbacksAndMessages(null)
                                            prefs.getString("endpoint",null)?.let{connect(it)}
                                        },Modifier.fillMaxWidth(),enabled=status!="Connecting",primary=true,leading=Glyph.Link)
                                    }
                                    if(grants.isEmpty()){
                                        if(saved && status!="Connected")Text("Or pair again with a new invitation:",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        LenaTextField(code,{code=it.take(2048)},placeholder=if(saved && status!="Connected")"New desktop invitation" else "Desktop invitation",password=true,singleLine=true)
                                        PillButton("Pair securely",{connect(code);code=""},Modifier.fillMaxWidth(),enabled=code.isNotBlank() && grants.isEmpty(),primary=!saved || status=="Connected",leading=Glyph.Lock)
                                    }
                                    if(device.isNotEmpty()){
                                        HorizontalDivider(color=Color.White.copy(alpha=0.08f))
                                        InfoRow("Device ID",device)
                                    }
                                    Text("Live chat disconnects when you leave. Enabled alerts check in the background.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                }
                            }
                            "Library"->Library(library,tasks,grants,alerts,"",libraryPage){
                                if(!it)configureAlerts(false)
                                else if(Build.VERSION.SDK_INT>=33)notifications.launch(Manifest.permission.POST_NOTIFICATIONS)
                                else configureAlerts(true)
                            }
                            "Tools"->PhoneTools(openGallery){openGallery=false}
                            "Core"->{
                                if("autonomy" in grants)GlassCard{
                                    Text("Autonomy",style=MaterialTheme.typography.titleMedium)
                                    Text(progressReport.ifBlank{"Check goals or pause new background work. Resume on your PC."})
                                    PillButton("Check progress",{client.send("autonomy",JSONObject().put("action","status"))})
                                    PillButton("Pause goals and schedules",{client.send("autonomy",JSONObject().put("action","pause"))})
                                }
                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.Core,LenaViolet,44.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column{
                                            Text("Desktop status",style=MaterialTheme.typography.titleMedium)
                                            Text("Read-only view of your paired PC. Ask Lena \"How busy is my desktop?\" to open this.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                    }
                                    Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)){
                                        for((op,title) in listOf("device" to "Desktop resources","tasks" to "Tasks")){
                                            PillButton(title,{client.send(op)},enabled=op in grants)
                                        }
                                    }
                                }
                            }
                            "Files"->{
                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.File,LenaViolet,42.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column{
                                            Text("Encrypted text exchange",style=MaterialTheme.typography.titleMedium)
                                            Text("Up to 24 KB between this phone and the paired PC.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                    }
                                    PillButton("Choose text file",{pickText.launch(arrayOf("text/plain"))},Modifier.fillMaxWidth(),leading=Glyph.File)
                                    LenaTextField(document,{document=it.take(24000)},label="Review content",maxLines=7)
                                    PillButton("Approve upload",{client.send("upload",JSONObject().put("text",document))},Modifier.fillMaxWidth(),enabled="upload" in grants && document.toByteArray().size in 1..24000,primary=true,leading=Glyph.Send)
                                    HorizontalDivider(color=Color.White.copy(alpha=0.08f))
                                    LenaTextField(ticket,{ticket=it.trim().take(64)},placeholder="Document ticket",singleLine=true)
                                    PillButton("Receive from desktop",{client.send("receive",JSONObject().put("ticket",ticket))},Modifier.fillMaxWidth(),enabled="receive" in grants && ticket.length==64,leading=Glyph.Download)
                                    PillButton("Run desktop text statistics",{client.send("analyze",JSONObject().put("ticket",ticket))},Modifier.fillMaxWidth(),enabled="analyze" in grants && ticket.length==64,leading=Glyph.Core)
                                    PillButton("Save reviewed text",{saveText.launch("Lena.txt")},Modifier.fillMaxWidth(),enabled=document.isNotBlank(),leading=Glyph.Check)
                                }
                            }
                            "Inbox"->{
                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.Inbox,LenaViolet,42.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column{
                                            Text("Alerts on this phone",style=MaterialTheme.typography.titleMedium)
                                            Text("Device only · source and category · no message content",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                    }
                                    Text("Android notification access is optional. Choose allowed apps before enabling it.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                    PillButton("Android notification access",{startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))},Modifier.fillMaxWidth(),leading=Glyph.Inbox)
                                }
                                GlassCard{
                                    Text("Allowed apps",style=MaterialTheme.typography.titleSmall)
                                    for(source in Inbox.sources.keys){
                                        Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)){
                                            for(key in listOf(source,"priority-"+source)){
                                                ChoiceChip(
                                                    if(key==source)source else "Priority · $source",
                                                    selected=key in enabled,
                                                    onClick={
                                                        val on=key !in enabled
                                                        getSharedPreferences("sources",MODE_PRIVATE).edit { putBoolean(key,on) }
                                                        enabled=if(on) enabled+key else enabled-key
                                                        if(!on && key==source)Inbox.entries.removeAll{it.source==source}
                                                    }
                                                )
                                            }
                                        }
                                    }
                                }
                                val notices=Inbox.entries.filter{System.currentTimeMillis()-it.time<86400000}
                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.Inbox,if(notices.any{it.priority})LenaPink else LenaViolet,42.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column(Modifier.weight(1f)){
                                            Text("Last 24 hours",style=MaterialTheme.typography.titleMedium)
                                            Text("${notices.size} alerts · ${notices.count{it.priority}} priority",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                    }
                                    val counts=notices.groupingBy{it.category}.eachCount()
                                    if(counts.isNotEmpty())Text(counts.entries.joinToString(" · "){it.key+" "+it.value},color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                    PillButton("Share counts with desktop once",{client.send("alerts",JSONObject().put("counts",JSONObject(counts)))},Modifier.fillMaxWidth(),enabled="alerts" in grants && notices.isNotEmpty(),leading=Glyph.Send)
                                }
                                for((source,items) in notices.sortedByDescending{it.priority}.groupBy{it.source}){
                                    GlassCard(padding=14.dp){
                                        Row(verticalAlignment=Alignment.CenterVertically){
                                            GlyphBadge(Glyph.Inbox,if(items.any{it.priority})LenaPink else LenaViolet,36.dp)
                                            Spacer(Modifier.width(10.dp))
                                            Column(Modifier.weight(1f)){
                                                Text(source,style=MaterialTheme.typography.titleSmall)
                                                Text("${items.size} alerts",color=LenaMuted,style=MaterialTheme.typography.labelSmall)
                                            }
                                        }
                                        for(item in items.sortedByDescending{it.priority}){
                                            Text(item.source+" · "+item.category+" · "+android.text.format.DateFormat.format("HH:mm",item.time),color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                        Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)){
                                            PillButton("Open $source",{runCatching{startActivity(requireNotNull(packageManager.getLaunchIntentForPackage(Inbox.sources.getValue(source))))}.onFailure{panel="App unavailable"}})
                                            PillButton("Draft reply",{brief="";platform=if(source=="Gmail")"Email" else source;text="";tab="Drafts";panel="Describe the reply without private details."})
                                            PillButton("Mark reviewed locally",{Inbox.entries.removeAll{it.source==source}})
                                        }
                                    }
                                }
                                if(notices.isNotEmpty())GlassCard(padding=14.dp){
                                    PillButton("Clear local alerts",{Inbox.entries.clear()},Modifier.fillMaxWidth())
                                }
                            }
                             "Drafts"->{
                                if("review_posts" in grants){
                                    ReviewQueue(desk,alerts){body->
                                        releaseDraft=null
                                        if(!client.send("review_posts",body))panel="Reconnect to review."
                                    }
                                    releaseDraft?.let{item->
                                        GlassCard{
                                            Text("Approved · "+item.getString("platform")+" · "+item.getString("account"))
                                            val copy=item.getString("text")
                                            Text(copy)
                                            Text("Verify the account in the app. Only you can publish.")
                                            PillButton("Copy approved text",{
                                                getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(android.content.ClipData.newPlainText("Approved draft",copy))
                                                panel="Copied. Paste into the chosen account."
                                            })
                                            ReviewHandoff(item.getString("platform"),copy){panel=it}
                                            PillButton("Dismiss",{releaseDraft=null})
                                        }
                                    }
                                }else GlassCard{Text("Social Assistant · Enable Post review in Neural Core → Phone Access Manager.")}

                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.Draft,LenaViolet,42.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column{
                                            Text("Drafts",style=MaterialTheme.typography.titleMedium)
                                            Text("Draft only · review before sharing",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                    }
                                    Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)){
                                        for(name in Inbox.sources.keys.map{if(it=="Gmail")"Email" else it}){
                                            ChoiceChip(name,selected=platform==name,onClick={platform=name})
                                        }
                                    }
                                    LenaTextField(brief,{brief=it.take(1600)},label="Brief for $platform",maxLines=4)
                                    PillButton("Prepare draft",{
                                        if(client.send("drafts",JSONObject().put("platform",platform).put("text",brief))){
                                            draft="";draftFor=platform;generating=true
                                        }
                                    },Modifier.fillMaxWidth(),enabled="drafts" in grants && brief.isNotBlank() && !generating,primary=true,leading=Glyph.Draft)
                                    if(draftFor==platform && draft.isNotBlank()){
                                        LenaTextField(draft,{draft=it.take(6000)},enabled=!generating,label="Review $platform draft",maxLines=7)
                                        if(!generating)ReviewHandoff(platform,draft){panel=it}
                                    }
                                }
                            }
                            "Privacy"->{
                                var revoke by remember{mutableStateOf(false)}
                                val net=getSystemService(android.net.ConnectivityManager::class.java)
                                val caps=net.getNetworkCapabilities(net.activeNetwork)
                                val network=when{caps==null->"Offline";caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI)->"Wi-Fi";caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_CELLULAR)->"Cellular";else->"Other"}
                                val battery=getSystemService(android.os.BatteryManager::class.java).getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
                                GlassCard{
                                    Row(verticalAlignment=Alignment.CenterVertically){
                                        GlyphBadge(Glyph.Lock,LenaViolet,42.dp)
                                        Spacer(Modifier.width(12.dp))
                                        Column{
                                            Text("Privacy and access",style=MaterialTheme.typography.titleMedium)
                                            Text("Android ${Build.VERSION.RELEASE} · ${Build.MODEL}",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                        }
                                    }
                                    InfoRow("Conversation",if(status!="Connected")"Offline" else if(sharedBrain)"Shared desktop tools and memory" else "Limited phone session")
                                    if(sharedBrain && status=="Connected")library.optJSONObject("neural")?.let { neural ->
                                        InfoRow("Active model",neural.optString("model"))
                                        InfoRow("PC vision",neural.optString("vision","Check desktop"))
                                        Text("Ask in Talk to inspect the PC screen. Approve each capture on the PC. Your phone screen is not shared.",color=LenaMuted)
                                        PillButton("Talk to Lena about my PC",{go("Talk")},Modifier.fillMaxWidth(),leading=Glyph.Mic)
                                        InfoRow("Personality",neural.optString("style"))
                                        InfoRow("Model assignments",neural.optInt("routed").toString())
                                        InfoRow("Notes retrieved",neural.optInt("recalled").toString())
                                        neural.optJSONArray("addons")?.let { plugins ->
                                            for(i in 0 until plugins.length()){
                                                val item=plugins.getJSONObject(i)
                                                InfoRow(item.optString("name"),if(item.optBoolean("enabled"))"Enabled" else "Disabled")
                                                val workflow=item.optString("workflow")
                                                if(workflow.isNotBlank())InfoRow("Workflow",workflow)
                                            }
                                        }
                                        PillButton("Refresh Neural Core",{client.send("sync")},Modifier.fillMaxWidth(),leading=Glyph.Core)
                                        Text("Manage profiles and approve add-ons on your PC in Resources & Models.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                    }
                                    InfoRow("Desktop grants",grants.joinToString().ifBlank{"none"})
                                    InfoRow("Microphone",if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)==PackageManager.PERMISSION_GRANTED)"granted" else "off")
                                    InfoRow("Phone","$network · $battery% · ${filesDir.freeSpace/1048576} MiB free")
                                    InfoRow("Device ID",device.ifBlank{if(prefs.contains("endpoint"))"connect to view" else "not paired"})
                                    InfoRow("Volume Down x2",if(volumeShortcut)"on · listens once, unlock to continue" else "off - enable below")
                                    PillButton("Android permissions",{startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,"package:$packageName".toUri()))},Modifier.fillMaxWidth(),leading=Glyph.Lock)
                                    PillButton("Volume shortcut settings",{runCatching{startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))}.onFailure{panel="Accessibility settings unavailable"}},Modifier.fillMaxWidth(),primary=!volumeShortcut,leading=Glyph.Mic)
                                    Text("Optional: double-press Volume Down in any app to open Lena and listen once. Android must allow Lena's accessibility service. Lena only watches Volume Down; it does not read screen content. Single presses keep normal volume control.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                }
                                GlassCard(background=LenaDanger.copy(alpha=0.07f),borderColor=LenaDanger.copy(alpha=0.22f)){
                                    Text("Pairing",style=MaterialTheme.typography.titleMedium)
                                    Text("Revoke ends access on the PC now. Forget clears this phone only and removes its keystore key; revoke the old device ID on desktop before pairing again.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
                                    if(grants.isNotEmpty())PillButton("Revoke this phone",{revoke=true},Modifier.fillMaxWidth(),danger=true,leading=Glyph.Lock)
                                    PillButton("Forget this device",{
                                        handler.removeCallbacksAndMessages(null);silence();configureAlerts(false);library=JSONObject();tasks=org.json.JSONArray();desk=JSONObject();releaseDraft=null;client.forget();prefs.edit { clear() };getSharedPreferences("sources",MODE_PRIVATE).edit { clear() };enabled=emptySet();Inbox.entries.clear();draft="";brief="";generating=false;device="";document="";ticket="";grants=emptySet();transcript="";text="";status="Disconnected";panel="Forgot this phone. Revoke the old device ID on desktop before pairing again.";requestConnect=true
                                    },Modifier.fillMaxWidth(),danger=true,leading=Glyph.Close)
                                }
                                if(revoke)AlertDialog(onDismissRequest={revoke=false},title={Text("Revoke this phone?")},
                                    text={Text("This ends every session for this device and removes its desktop session prefs. Verify revocation on the desktop before pairing again.")},
                                    dismissButton={TextButton({revoke=false}){Text("Cancel")}},
                                    confirmButton={TextButton({
                                        revoke=false
                                        if(client.send("revoke_self"))panel="Revoking this phone…"
                                        else panel="Offline. Revoke on desktop."
                                    }){Text("Revoke access")}})
                            }
                        }
                        Spacer(Modifier.height(2.dp))
                    }
                }
                DockBar(tab,{go(it)}){moreOpen=true}
            }
            if(tab=="Talk"){
                action?.let{current->
                    key(current){
                        val tool=current.optString("kind")
                        val page=when(tool){
                            "tasks"->"Tasks"
                            "memory"->"Memory"
                            "projects"->"Projects"
                            "recent"->"Recent"
                            else->null
                        }
                        val screen=when(tool){
                            "files"->"Files"
                            "inbox"->"Inbox"
                            "privacy","device"->"Privacy"
                            "connect"->"Connect"
                            "core"->"Core"
                            "review_posts"->"Drafts"
                            "drafts"->"Drafts"
                            else->null
                        }
                        if(screen!=null || page!=null){
                            LaunchedEffect(current){
                                action=null
                                if(page!=null)libraryPage=page
                                tab=screen?:"Library"
                                panel=""
                                transcript+="Opened "+(page?:screen)+"."
                            }
                        }else if(tool=="launchApp"){
                            OpenInstalled(current.optString("app"),current.optString("mode","launch"),current.optString("query"),{active && action===current}){result->
                                if(action===current){
                                    action=null
                                    panel=result
                                    transcript=(transcript+result).takeLast(10000)
                                }
                            }
                        }else if(tool=="gallery"){
                            LaunchedEffect(current){action=null;openGallery=true;tab="Tools";transcript+="Opening photo studio."}
                        }else Handset(current,{status,area->
                            if(active && action===current){
                                val request=JSONObject().put("locationSpeech",current.getString("locationSpeech"))
                                    .put("status",status).put("area",area)
                                action=null
                                if(client.send("voice",request)){
                                    transcript=(transcript+"Location reply · audio").takeLast(10000)
                                }else{
                                    silence();panel="Could not reach Lena’s voice."
                                }
                            }
                        }){result->
                            if(action===current){
                                transcript=(transcript+result).takeLast(10000)
                                action=null
                            }
                        }
                    }
                }
            }
            MoreSheet(moreOpen,tab,{moreOpen=false;go(it)}){moreOpen=false}
        }
    }

    @Composable private fun ReviewHandoff(platform:String,content:String,report:(String)->Unit){
        val target=Inbox.sources.getValue(if(platform=="Email")"Gmail" else platform)
        var confirm by remember(target,content){mutableStateOf(false)}
        val fingerprint=remember(target,content){
            android.util.Base64.encodeToString(java.security.MessageDigest.getInstance("SHA-256")
                .digest((target+"\u0000"+content).toByteArray()),android.util.Base64.NO_WRAP)
        }
        PillButton("Review handoff to $platform",{confirm=true},Modifier.fillMaxWidth(),leading=Glyph.Send)
        if(confirm)AlertDialog(onDismissRequest={confirm=false},title={Text("Open $platform with this draft?")},
            text={Column(Modifier.verticalScroll(rememberScrollState())){
                Text("The app receives this text. Choose the recipient and confirm there. Delivery is unknown.")
                Text(content)
            }},
            dismissButton={TextButton({confirm=false}){Text("Cancel")}},
            confirmButton={TextButton({
                confirm=false
                val prior=prefs.getStringSet("handoffs",emptySet()).orEmpty()
                if(fingerprint in prior) report("Already handed off. Check the destination app.")
                else if(prior.size>=256)report("Handoff history full")
                else runCatching{
                    startActivity(Intent(Intent.ACTION_SEND).setType("text/plain").setPackage(target).putExtra(Intent.EXTRA_TEXT,content))
                    prefs.edit { putStringSet("handoffs",prior+fingerprint) }
                    report("Opened $platform · delivery unknown")
                }.onFailure{report("This app does not accept text sharing")}
            }){Text("Open draft")}})
    }
}

private fun panelText(value:Any?):String=when(value){
    is JSONObject->when{
        value.has("cpu") && value.has("ram")->"Desktop load: CPU ${value.opt("cpu")}% · RAM ${value.opt("ram")}%"+
            value.optString("inference").takeIf{it.isNotBlank()}?.let{" · inference $it"}.orEmpty()
        value.has("shared_counts")->{
            val counts=value.optJSONObject("shared_counts")
            if(counts==null)"Counts shared with desktop." else "Counts shared with desktop: "+
                counts.keys().asSequence().joinToString(" · "){key->"$key ${counts.optInt(key)}"}
        }
        else->value.toString(2)
    }
    is org.json.JSONArray->if(value.length()==0)"No tasks." else (0 until value.length()).joinToString("\n"){index->
        val item=value.optJSONObject(index)
        if(item==null)value.optString(index) else "• ${item.optString("title").ifBlank{item.optString("id")}} — ${item.optString("status").ifBlank{"status unknown"}}"
    }.take(1200)
    else->value.toString()
}

private fun panelTitle(tab:String)=when(tab){
    "Cards"->"Cards"
    "Library"->"Library"
    "Tools"->"Studio"
    "Connect"->"Connect"
    "Core"->"Desktop status"
    "Files"->"Files"
    "Inbox"->"Alerts"
    "Drafts"->"Drafts"
    "Privacy"->"Privacy"
    else->tab
}

private fun panelSubtitle(tab:String)=when(tab){
    "Cards"->"Synced from Neural Core"
    "Library"->"Recent, projects, memory and tasks"
    "Tools"->"Photo studio and location"
    "Connect"->"Private gateway pairing"
    "Core"->"Read-only PC resources"
    "Files"->"Encrypted text between phone and PC"
    "Inbox"->"Optional notification summaries"
    "Drafts"->"Social Assistant · review before sharing"
    "Privacy"->"Phone status, permissions and pairing"
    else->""
}
