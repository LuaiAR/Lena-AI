package local.lena.mobile

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.*
import java.security.cert.X509Certificate
import java.security.cert.CertificateException
import java.security.spec.ECGenParameterSpec
import java.util.concurrent.TimeUnit
import javax.net.ssl.*
import okhttp3.*
import org.json.JSONObject

class Companion(
    private val refused:()->Unit={},
    private val update:(JSONObject)->Unit
) : WebSocketListener() {
    @Volatile private var socket:WebSocket?=null
    private var seq=0
    private var invite=""
    @Volatile private var ready=false
    private val alias="LenaMobileV1"

    private var fallback:String?=null

    @Synchronized fun disconnect(){
        fallback=null
        ready=false
        val old=socket
        socket=null
        old?.cancel()
        invite=""
    }

    fun forget(){
        disconnect()
        KeyStore.getInstance("AndroidKeyStore").apply{load(null);deleteEntry(alias)}
    }

    @Synchronized fun connect(code:String,alternate:String?=null){
        disconnect()
        val fields=code.trim().split('|')
        require(fields.size in 2..3)
        val host=fields[0]
        val octets=host.split('.').map{it.toInt()}
        require(octets.size==4 && octets.all{it in 0..255} && octets.joinToString(".")==host)
        val a=octets[0];val b=octets[1]
        require(a==10 || a==192 && b==168 || a==172 && b in 16..31 || a==100 && b in 64..127)
        if(fields.size==2 && alternate!=null && alternate.count{it=='|'}==1){
            val ip=alternate.substringBefore('|').split('.')
            if(ip.size==4 && ip[0]=="100" && (ip[1].toIntOrNull()?:0) in 64..127)fallback=alternate
        }
        val pin=fields[1]
        invite=fields.getOrElse(2){""}
        val der=Base64.decode(pin,Base64.DEFAULT)
        val cert=java.security.cert.CertificateFactory.getInstance("X.509")
            .generateCertificate(der.inputStream()) as X509Certificate
        cert.checkValidity()
        cert.verify(cert.publicKey)
        val pinned=KeyStore.getInstance(KeyStore.getDefaultType()).apply{
            load(null,null)
            setCertificateEntry("desktop",cert)
        }
        val trust=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply{
            init(pinned)
        }.trustManagers.filterIsInstance<X509TrustManager>().single()
        val ctx=SSLContext.getInstance("TLS").apply{init(null,arrayOf<TrustManager>(trust),null)}
        val client=OkHttpClient.Builder().sslSocketFactory(ctx.socketFactory,trust)
            .proxy(java.net.Proxy.NO_PROXY).followRedirects(false).followSslRedirects(false)
            .connectTimeout(if(fallback==null) 10L else 3L,TimeUnit.SECONDS)
            .pingInterval(10,TimeUnit.SECONDS).build()
        socket=client.newWebSocket(Request.Builder().url("wss://$host:9443/").build(),this)
    }

    private fun encode(bytes:ByteArray)=Base64.encodeToString(bytes,Base64.NO_WRAP)
    override fun onMessage(webSocket:WebSocket,text:String){
        if(socket!==webSocket)return
        try{
            val obj=JSONObject(text)
            if(obj.has("challenge")){
                val ks=KeyStore.getInstance("AndroidKeyStore").apply{load(null)}
                if(!ks.containsAlias(alias)){
                    val generator=KeyPairGenerator.getInstance("EC","AndroidKeyStore")
                    generator.initialize(KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_SIGN)
                        .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                        .setDigests(KeyProperties.DIGEST_SHA256).build())
                    generator.generateKeyPair()
                }
                val signature=Signature.getInstance("SHA256withECDSA").apply{
                    initSign(ks.getKey(alias,null) as PrivateKey)
                    update(obj.getString("challenge").toByteArray())
                }.sign()
                webSocket.send(JSONObject().put("key",encode(ks.getCertificate(alias).publicKey.encoded))
                    .put("signature",encode(signature)).put("invite",invite).toString())
                invite=""
                return
            }
            if(obj.has("ready")){seq=0;ready=true}
            update(obj)
        }catch(e:Exception){webSocket.cancel();failed(webSocket)}
    }
    @Synchronized fun send(op:String,body:JSONObject=JSONObject()):Boolean {
        if(!ready)return false
        return socket?.send(JSONObject().put("op",op).put("seq",++seq).put("body",body).toString())==true
    }
    @Synchronized private fun failed(ws:WebSocket,code:Int=0){
        val next=fallback
        if(code!=4001 && socket===ws && !ready && next!=null){
            try{connect(next)}catch(e:Exception){disconnect();update(JSONObject().put("offline",true))}
            return
        }
        if(socket===ws){
            disconnect();update(JSONObject().put("offline",true))
            if(code==4001)refused()
        }
    }
    override fun onFailure(webSocket:WebSocket,t:Throwable,response:Response?)=failed(webSocket)
    override fun onClosing(webSocket:WebSocket,code:Int,reason:String){
        webSocket.close(1000,null)
        failed(webSocket,code)
    }
}
