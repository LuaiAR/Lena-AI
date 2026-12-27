package local.lena.mobile

import android.app.*
import android.app.job.*
import android.content.*
import android.os.*
import androidx.core.content.edit
import org.json.JSONObject

class TaskAlerts:JobService(){
    companion object {
        const val JOB=4801
        fun enable(context:Context,on:Boolean){
            val jobs=context.getSystemService(JobScheduler::class.java)
            val prefs=context.getSharedPreferences("lena",MODE_PRIVATE)
            val enabled=on && jobs.schedule(JobInfo.Builder(JOB,ComponentName(context,TaskAlerts::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(900000L).build())==JobScheduler.RESULT_SUCCESS
            if(!enabled)jobs.cancel(JOB)
            prefs.edit{putBoolean("alerts",enabled);remove("digest")}
        }
    }
    private var connection:CompanionClient?=null
    private val main=Handler(Looper.getMainLooper())
    private fun release(){
        main.removeCallbacksAndMessages(null)
        connection?.disconnect()
        connection=null
    }
    override fun onStopJob(params:JobParameters):Boolean{release();return false}
    override fun onStartJob(params:JobParameters):Boolean{
        val prefs=getSharedPreferences("lena",MODE_PRIVATE)
        val endpoint=prefs.getString("endpoint",null)?:return false
        if(!prefs.getBoolean("alerts",false))return false
        fun finish(){release();jobFinished(params,false)}
        lateinit var client:CompanionClient
        client=CompanionClient{obj->main.post{
            if(connection!==client)return@post
            val scopes=obj.optJSONArray("ready")
            if(scopes!=null && (0 until scopes.length()).any{scopes.getString(it)=="tasks"}){
                if((0 until scopes.length()).any{scopes.getString(it)=="review_posts"})client.send("review_posts",JSONObject().put("action","list"))
                client.send("tasks",JSONObject().put("updates",true))
            }else{
                obj.optJSONObject("assistant")?.let{checkReviews(this,it);return@post}
                val tasks=obj.optJSONArray("updates")
                if(tasks!=null && prefs.getBoolean("alerts",false) && prefs.getString("endpoint",null)==endpoint){
                    val digest=android.util.Base64.encodeToString(java.security.MessageDigest.getInstance("SHA-256")
                        .digest(tasks.toString().toByteArray()),android.util.Base64.NO_WRAP)
                    val old=prefs.getString("digest",null)
                    if(old!=null && old!=digest && !postTaskAlert(this,false)){finish();return@post}
                    prefs.edit{putString("digest",digest)}
                }
                finish()
            }
        }}
        connection=client
        main.postDelayed({finish()},20000)
        Thread{runCatching{client.connect(endpoint,prefs.getString("tailnet",null))}.onFailure{main.post{if(connection===client)finish()}}
            main.post{if(connection!==client)client.disconnect()}
        }.start()
        return true
    }
}
internal fun postTaskAlert(context:Context,test:Boolean,reviews:Boolean=false):Boolean{
    val job=if(reviews)4803 else if(test)4802 else TaskAlerts.JOB
    val manager=context.getSystemService(NotificationManager::class.java)
    if(!manager.areNotificationsEnabled())return false
    manager.createNotificationChannel(NotificationChannel("tasks","Task updates",NotificationManager.IMPORTANCE_DEFAULT))
    val open=PendingIntent.getActivity(context,if(reviews)4803 else 0,Intent(context,MainActivity::class.java)
        .putExtra("reviews",reviews).putExtra("tasks",!reviews).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP),PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    return try{
        manager.notify(job,Notification.Builder(context,"tasks").setSmallIcon(R.drawable.lena)
            .setVisibility(Notification.VISIBILITY_PRIVATE).setContentTitle("Lena")
            .setContentText(if(reviews)"A draft is ready for your review" else if(test)"Test notification · task alerts enabled" else "Your task list changed").setContentIntent(open).setAutoCancel(true).build())
        true
    }catch(_:SecurityException){TaskAlerts.enable(context,false);false}
}
private typealias CompanionClient = local.lena.mobile.Companion

internal fun checkReviews(context:Context,desk:JSONObject){
    val prefs=context.getSharedPreferences("lena",Context.MODE_PRIVATE)
    if(!prefs.getBoolean("alerts",false))return
    val items=desk.optJSONArray("items")?:return
    val digest=(0 until items.length()).map{items.getJSONObject(it)}.filter{it.optString("state")=="review"}
        .joinToString{it.getString("id")+":"+it.getInt("rev")}
    if(digest==prefs.getString("reviewDigest",""))return
    if(digest.isEmpty()||postTaskAlert(context,false,true))prefs.edit{putString("reviewDigest",digest)}
}
