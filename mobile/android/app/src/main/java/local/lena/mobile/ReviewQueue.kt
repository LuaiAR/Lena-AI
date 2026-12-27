package local.lena.mobile

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import org.json.JSONObject

@Composable
fun ReviewQueue(desk:JSONObject,alerts:Boolean,send:(JSONObject)->Unit){
    val rows=desk.optJSONArray("items")
    GlassCard{
        Text("Social Assistant",style=MaterialTheme.typography.titleLarge)
        Text("Approval releases one draft to this phone. No automatic posting or spending.")
        Text(if(alerts)"Review alerts on" else "For reminders enable task alerts under Library → Tasks.")
        Text(desk.optString("result","Create schedules in Neural Core on your PC."),color=LenaMuted)
        PillButton("Refresh queue",{send(JSONObject().put("action","list"))})
    }
    if(rows==null)return
    for(i in 0 until rows.length()){
        val row=rows.getJSONObject(i)
        key(row.getString("id"),row.getInt("rev")){
            val name=row.getString("platform")+" · "+row.getString("account")
            val state=row.getString("state")
            var copy by remember{mutableStateOf(row.getString("text"))}
            var confirm by remember{mutableStateOf(false)}
            fun act(action:String){
                send(JSONObject().put("action",action).put("id",row.getString("id")).put("rev",row.getInt("rev")).put("text",copy))
            }
            GlassCard{
                Text(name,style=MaterialTheme.typography.titleMedium)
                Text(row.getString("topic")+" · "+state+" · "+java.text.DateFormat.getDateTimeInstance().format(java.util.Date(row.getLong("due")*1000)))
                if(state=="review"){
                    Text(row.optString("tip"))
                    LenaTextField(copy,{copy=it.take(1200)},label="Exact post",maxLines=10)
                    if(copy!=row.getString("text"))PillButton("Save for new review",{act("edit")},enabled=copy.isNotBlank())
                    else PillButton("Review and approve",{confirm=true},primary=true)
                }
                if(state=="review"||state=="failed")PillButton("Regenerate",{act("retry")})
                if(state!="released")PillButton("Reject and stop plan",{act("reject")})
            }
            if(confirm)AlertDialog(onDismissRequest={confirm=false},title={Text("Approve for "+name+"?")},
                text={Column(Modifier.verticalScroll(rememberScrollState())){Text(copy);Text("Manual sharing only · no payment")}},
                dismissButton={TextButton({confirm=false}){Text("Cancel")}},
                confirmButton={TextButton({confirm=false;act("approve")}){Text("Approve exact text")}})
        }
    }
}
