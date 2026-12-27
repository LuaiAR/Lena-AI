package local.lena.mobile

import android.annotation.SuppressLint
import android.media.*
import android.util.Base64
import org.json.JSONObject
import java.util.concurrent.Executors
import kotlin.math.sqrt

class Speech(private val send:(JSONObject)->Boolean, val meter:(Float)->Unit, val ended:(Boolean)->Unit){
    @Volatile private var recording=false
    @Volatile private var generation=0
    private val speaker=Executors.newSingleThreadExecutor()
    private var track:AudioTrack?=null
    private var frames=0L
    fun stop(){
        generation++
        recording=false
        speaker.execute {
            track?.let{it.pause();it.flush();it.release()}
            track=null
            frames=0
        }
    }
    fun finish(){recording=false}
    private fun level(bytes:ByteArray,offset:Int,n:Int):Float{
        var power=0.0
        for(i in offset until offset+n-1 step 2){
            val sample=(bytes[i].toInt() and 255) or (bytes[i+1].toInt() shl 8)
            power+=sample.toDouble()*sample
        }
        return sqrt(power*2/n).toFloat()
    }
    @SuppressLint("MissingPermission")
    fun start(auto:Boolean,ticket:String,placeReply:Boolean,oneShot:Boolean=false){
        stop()
        val id=generation
        recording=true
        Thread{
            var input:AudioRecord?=null
            var sent=false
            try{
                val format=AudioFormat.CHANNEL_IN_MONO
                val pcm=AudioFormat.ENCODING_PCM_16BIT
                val mic=AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION,16000,format,pcm,maxOf(16000,AudioRecord.getMinBufferSize(16000,format,pcm)))
                input=mic
                mic.startRecording()
                val buffer=ByteArray(1600)
                val lead=java.util.ArrayDeque<ByteArray>()
                var total=0
                var waitingFrames=0
                var voiced=0
                var quiet=0
                var floor=80f
                val batch=java.io.ByteArrayOutputStream()
                fun push(frame:ByteArray){
                    batch.write(frame)
                    if(batch.size()<8000 && frame.isNotEmpty())return
                    if(id!=generation || batch.size()==0)return
                    val data=batch.toByteArray()
                    batch.reset()
                    check(send(JSONObject().put("start",total==0)
                        .put("pcm",Base64.encodeToString(data,Base64.NO_WRAP))))
                    total+=data.size
                }
                while(recording && id==generation && total<480000){
                    val n=mic.read(buffer,0,buffer.size)
                    check(n==buffer.size)
                    if(id!=generation)return@Thread
                    val rms=level(buffer,0,n)
                    meter((rms/3400).coerceAtMost(1f))
                    val loud=rms>maxOf(240f,floor*3)
                    if(auto && total==0 && batch.size()==0){
                        lead.add(buffer.copyOf())
                        if(lead.size>6)lead.removeFirst()
                        voiced=if(loud)voiced+1 else 0
                        if(!loud)floor=.94f*floor+.06f*rms
                        // A shortcut should never leave the mic waiting indefinitely.
                        if(oneShot && ++waitingFrames>=240 && voiced<3)break
                        if(voiced<3)continue
                        lead.forEach{push(it)}
                        continue
                    }
                    push(buffer)
                    quiet=if(loud)0 else quiet+1
                    if(auto && quiet>=16)break
                }
                push(ByteArray(0))
                if(total>0 && id==generation)sent=send(JSONObject().put("phoneAction",ticket).put("spokenLocation",true).put("placeReply",placeReply).put("end",true).put("pcm",""))
            }catch(_:Exception){sent=false}finally{
                input?.release()
                if(id==generation){recording=false;ended(sent)}
            }
        }.start()
    }
    fun play(obj:JSONObject){
        val id=generation
        speaker.execute{
            if(id!=generation)return@execute
            val rate=obj.getInt("rate")
            if(rate !in 8000..48000)return@execute
            if(track==null)track=AudioTrack.Builder().setAudioFormat(AudioFormat.Builder()
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setBufferSizeInBytes(maxOf(rate/5, AudioTrack.getMinBufferSize(rate,AudioFormat.CHANNEL_OUT_MONO,AudioFormat.ENCODING_PCM_16BIT))).build().apply{play()}
            val pcm=Base64.decode(obj.getString("audio"),Base64.DEFAULT)
            var offset=0
            while(id==generation && offset<pcm.size){
                val n=track!!.write(pcm,offset,minOf(rate/10 and -2,pcm.size-offset))
                if(n<=0)break
                meter((level(pcm,offset,n)/4800).coerceAtMost(1f))
                offset+=n
                frames+=n/2
            }
        }
    }
    fun drain(done:()->Unit){
        val id=generation
        speaker.execute{
            var waits=0
            while(id==generation && (track?.playbackHeadPosition?:0)<frames && waits++<60)Thread.sleep(20)
            if(id==generation)done()
        }
    }
    fun close(){stop();speaker.shutdown()}
}
