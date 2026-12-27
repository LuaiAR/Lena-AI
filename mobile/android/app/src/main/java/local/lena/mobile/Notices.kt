package local.lena.mobile

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import androidx.compose.runtime.mutableStateListOf

data class Notice(val id:String,val source:String,val category:String,val time:Long,val priority:Boolean)

object Inbox {
    val entries=mutableStateListOf<Notice>()
    val sources=mapOf("WhatsApp" to "com.whatsapp","Telegram" to "org.telegram.messenger",
        "X" to "com.twitter.android","Instagram" to "com.instagram.android","Facebook" to "com.facebook.katana",
        "TikTok" to "com.zhiliaoapp.musically","YouTube" to "com.google.android.youtube","Gmail" to "com.google.android.gm")
}
class Notices:NotificationListenerService(){
    override fun onNotificationPosted(sbn:StatusBarNotification){
        val source=Inbox.sources.entries.firstOrNull{it.value==sbn.packageName}?.key?:return
        val rules=getSharedPreferences("sources",MODE_PRIVATE)
        if(!rules.getBoolean(source,false))return
        if(sbn.notification.visibility==Notification.VISIBILITY_SECRET || sbn.isOngoing)return
        val kind=when(sbn.notification.category){
            Notification.CATEGORY_MESSAGE->"Message"
            Notification.CATEGORY_CALL->"Call"
            Notification.CATEGORY_EMAIL->"Mail"
            else->"Update"
        }
        val id=sbn.key
        Inbox.entries.removeAll{it.id==id || System.currentTimeMillis()-it.time>86400000}
        Inbox.entries.add(0,Notice(id,source,kind,sbn.postTime,kind=="Call" || rules.getBoolean("priority-"+source,false)))
        while(Inbox.entries.size>60)Inbox.entries.removeAt(Inbox.entries.lastIndex)
    }
    override fun onListenerDisconnected(){Inbox.entries.clear()}
}
