package local.lena.mobile

import android.Manifest.permission.*
import android.annotation.SuppressLint
import android.content.*
import android.content.pm.PackageManager
import android.location.LocationManager
import android.os.CancellationSignal
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.RequestMultiplePermissions
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.location.LocationManagerCompat
import androidx.core.net.toUri
import java.util.Locale
import kotlinx.coroutines.launch

@SuppressLint("MissingPermission")
@Composable fun LocationPanel(automatic:Boolean=false,report:((String,String)->Unit)?=null){
    val scope=rememberCoroutineScope()
    val context=LocalContext.current
    val manager=context.getSystemService(LocationManager::class.java)
    var request by remember{mutableStateOf<CancellationSignal?>(null)}
    var point by remember{mutableStateOf("")}
    var message by remember{mutableStateOf("One fix only. Coordinates stay here unless you open Maps.")}
    fun granted(name:String)=ContextCompat.checkSelfPermission(context,name)==PackageManager.PERMISSION_GRANTED
    fun locate(){
        point=""
        if(!manager.isLocationEnabled){message="Location is disabled";report?.invoke("disabled","");return}
        val providers=listOf("fused","network","gps").filter{
            (it!="gps" || granted(ACCESS_FINE_LOCATION)) &&
                runCatching{manager.isProviderEnabled(it)}.getOrDefault(false)
        }
        if(providers.isEmpty()){message="Location unavailable";report?.invoke("unavailable","");return}
        val signal=CancellationSignal()
        val pending=providers.associateWith{CancellationSignal()}
        val main=android.os.Handler(android.os.Looper.getMainLooper())
        request=signal
        message="Locating…"
        fun age(fix:android.location.Location)=
            (android.os.SystemClock.elapsedRealtimeNanos()-fix.elapsedRealtimeNanos)/1000000000L
        fun finish(fix:android.location.Location?,cached:Boolean){
            if(request!==signal || signal.isCanceled)return
            request=null
            signal.cancel()
            if(fix==null){message="No recent fix. Try outdoors.";report?.invoke("missing","");return}
            if(report!=null){
                scope.launch{
                    val label=spokenArea(context,fix)
                    if(label==null)report("unnamed","")
                    else report(if(cached)"cached" else "fresh",label)
                }
                return
            }
            point=String.format(Locale.US,"%.6f,%.6f",fix.latitude,fix.longitude)
            val kind=if(cached)"Last known" else "Location"
            message=kind+" · "+age(fix).coerceAtLeast(0)+" s ago · ±"+fix.accuracy.toInt()+" m\n"+point
        }
        fun fallback(){
            if(request!==signal || signal.isCanceled)return
            val last=(providers+"passive").mapNotNull{runCatching{manager.getLastKnownLocation(it)}.getOrNull()}
                .filter{age(it) in 0L..300L}.maxByOrNull{it.elapsedRealtimeNanos}
            finish(last,true)
        }
        val timeout=Runnable{fallback()}
        signal.setOnCancelListener{
            main.removeCallbacks(timeout)
            pending.values.forEach{it.cancel()}
        }
        main.postDelayed(timeout,25000)
        var remaining=pending.size
        for((provider,child) in pending){
            if(signal.isCanceled)break
            runCatching{
                LocationManagerCompat.getCurrentLocation(manager,provider,child,ContextCompat.getMainExecutor(context)){fix->
                    if(fix!=null && age(fix) in 0L..60L)finish(fix,false)
                    else if(--remaining==0)fallback()
                }
            }.onFailure{if(--remaining==0)fallback()}
        }
    }
    val ask=rememberLauncherForActivityResult(RequestMultiplePermissions()){
        if(granted(ACCESS_COARSE_LOCATION))locate() else {message="Location access declined";report?.invoke("denied","")}
    }
    val lifecycle=androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    DisposableEffect(lifecycle){
        val observer=androidx.lifecycle.LifecycleEventObserver{_,event->
            if(event==androidx.lifecycle.Lifecycle.Event.ON_STOP){
                request?.cancel();request=null;point="";message="Location cleared"
            }
        }
        lifecycle.addObserver(observer)
        onDispose{lifecycle.removeObserver(observer);request?.cancel();request=null}
    }
    LaunchedEffect(Unit){
        if(automatic){
            if(granted(ACCESS_COARSE_LOCATION))locate()
            else ask.launch(arrayOf(ACCESS_COARSE_LOCATION,ACCESS_FINE_LOCATION))
        }
    }
    if(report!=null)return
    GlassCard{
        Row(verticalAlignment=Alignment.CenterVertically){
            GlyphBadge(Glyph.Core,LenaCyan,44.dp)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)){
                Text("Location",style=MaterialTheme.typography.titleMedium)
                Text("One fix only · used on request for nearby answers.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
            }
        }
        Text(message,color=if(point.isNotBlank())LenaText else LenaMuted,style=MaterialTheme.typography.bodyMedium)
        when{
            request!=null->PillButton("Cancel fix",{request?.cancel();request=null;message="Cancelled"},Modifier.fillMaxWidth(),danger=true,leading=Glyph.Stop)
            else->PillButton(
                if(point.isBlank())"Find my location" else "Refresh location",
                {if(granted(ACCESS_COARSE_LOCATION))locate() else ask.launch(arrayOf(ACCESS_COARSE_LOCATION,ACCESS_FINE_LOCATION))},
                Modifier.fillMaxWidth(),primary=true,leading=Glyph.Core
            )
        }
        if(point.isNotEmpty())PillButton("Open in Maps",{
            runCatching{context.startActivity(Intent(Intent.ACTION_VIEW,"geo:$point?q=$point".toUri()))}
                .onFailure{message="Install a maps app"}
        },Modifier.fillMaxWidth(),leading=Glyph.Link)
    }
}
