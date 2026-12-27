package local.lena.mobile

import android.Manifest
import android.app.KeyguardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.os.*
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import java.util.UUID
import org.json.JSONObject

/** Process-local handoff. Never put microphone data in an Intent or saved state. */
internal object PendingVoice {
    const val EXTRA="local.lena.mobile.captured"
    private var token=""
    private var expires=0L
    private var audio:List<JSONObject>?=null
    fun put(frames:List<JSONObject>):String{
        val id=UUID.randomUUID().toString()
        token=id
        expires=SystemClock.elapsedRealtime()+15000
        audio=frames
        Handler(Looper.getMainLooper()).postDelayed({if(token==id)clear()},15000)
        return id
    }
    fun take(id:String):List<JSONObject>?{
        if(id.isBlank() || token!=id)return null
        val value=audio
        val valid=SystemClock.elapsedRealtime()<expires
        clear()
        return if(valid)value else null
    }
    fun clear(){token="";audio=null;expires=0L}
}

/** Never display the conversation or run phone tools above the keyguard. */
class LockedVoiceActivity:ComponentActivity(){
    private val guard by lazy{getSystemService(KeyguardManager::class.java)}
    private val handler=Handler(Looper.getMainLooper())
    private val frames=mutableListOf<JSONObject>()
    @Volatile private var accepting=false
    private var started=false
    private var ready by mutableStateOf(false)
    private var unlocking by mutableStateOf(false)
    private var status by mutableStateOf("Preparing microphone…")
    private var power by mutableFloatStateOf(0f)
    private val speech=Speech({frame->
        synchronized(frames){
            if(!accepting || frames.size>=64)false
            else{frames.add(frame);true}
        }
    },{v->runOnUiThread{if(accepting)power=v}}){ok->
        runOnUiThread{
            if(accepting){
                accepting=false
                ready=ok
                status=if(ok)"Command recorded" else "No speech captured"
                handler.removeCallbacksAndMessages(null)
                handler.postDelayed({discard()},if(ok)30000L else 1700L)
            }
        }
    }
    override fun onCreate(savedInstanceState:Bundle?){
        super.onCreate(savedInstanceState)
        if(savedInstanceState!=null || !VolumeLenaService.consume(this,intent)){
            finish()
            return
        }
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE or WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContent{
            LenaTheme{
                Surface(Modifier.fillMaxSize(),color=Color(0xff101225)){
                    Column(Modifier.fillMaxSize().padding(32.dp),verticalArrangement=Arrangement.Center,
                        horizontalAlignment=Alignment.CenterHorizontally){
                        Text("LENA",color=LenaViolet,style=MaterialTheme.typography.titleLarge)
                        LenaOrb(Modifier.weight(1f, fill=false).size(172.dp), level=power, listening=accepting && !ready)
                        Text(status,color=Color.White,style=MaterialTheme.typography.headlineMedium,textAlign=TextAlign.Center)
                        Spacer(Modifier.height(20.dp))

                        Spacer(Modifier.height(18.dp))
                        Text(if(ready)"Continue only if this was your command. Unlock to send it to your paired PC."
                            else "One voice command. Nothing leaves your phone until you unlock.",
                            color=LenaMuted,textAlign=TextAlign.Center)
                        Spacer(Modifier.height(28.dp))
                        if(ready)Button(onClick={authenticate()},enabled=!unlocking){Text("Unlock and continue")}
                        TextButton(onClick={discard()}){Text("Cancel",color=LenaViolet)}
                    }
                }
            }
        }
    }
    override fun onResume(){
        super.onResume()
        if(started || isFinishing)return
        started=true
        if(checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED){
            status="Unlock and enable microphone access in Lena"
            handler.postDelayed({discard()},3500)
            return
        }
        status="Listening…"
        accepting=true
        handler.postDelayed({discard()},29000)
        speech.start(true,"",false,true)
    }
    private fun authenticate(){
        if(!ready || unlocking)return
        unlocking=true
        if(!guard.isKeyguardLocked && !guard.isDeviceLocked){deliver();return}
        guard.requestDismissKeyguard(this,object:KeyguardManager.KeyguardDismissCallback(){
            override fun onDismissSucceeded(){deliver()}
            override fun onDismissCancelled(){discard()}
            override fun onDismissError(){discard()}
        })
    }
    private fun deliver(){
        if(isFinishing || isDestroyed || !ready || !unlocking || guard.isDeviceLocked || guard.isKeyguardLocked){
            discard()
            return
        }
        val token=PendingVoice.put(synchronized(frames){frames.toList()})
        startActivity(Intent(this,MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(PendingVoice.EXTRA,token))
        discard()
    }
    private fun discard(){
        accepting=false
        ready=false
        handler.removeCallbacksAndMessages(null)
        synchronized(frames){frames.clear()}
        if(!isFinishing && !isDestroyed)finish()
    }
    override fun onPause(){
        if(!unlocking)discard()
        super.onPause()
    }
    override fun onStop(){
        if(!unlocking || !getSystemService(PowerManager::class.java).isInteractive)discard()
        super.onStop()
    }
    override fun onDestroy(){
        accepting=false
        handler.removeCallbacksAndMessages(null)
        speech.close()
        synchronized(frames){frames.clear()}
        super.onDestroy()
    }
}
