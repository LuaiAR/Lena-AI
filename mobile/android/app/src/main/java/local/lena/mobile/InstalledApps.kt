package local.lena.mobile

import android.content.ComponentName
import android.content.Intent
import android.app.SearchManager
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private data class Entry(val title:String,val component:ComponentName)

private fun keyFor(name:String)=java.text.Normalizer.normalize(name.lowercase(),java.text.Normalizer.Form.NFKD)
    .filter{it.isLetterOrDigit() || it=='+' || it=='#'}

@Suppress("DEPRECATION")
private fun MainActivity.launchers():List<Entry>{
    val pm=packageManager
    val intent=Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
    return pm.queryIntentActivities(intent,0).mapNotNull { info ->
        val a=info.activityInfo
        if(!a.exported || !a.enabled || !a.applicationInfo.enabled)return@mapNotNull null
        val title=runCatching{info.loadLabel(pm).toString().trim()}.getOrDefault(a.packageName)
        Entry(title,ComponentName(a.packageName,a.name))
    }.distinctBy{it.component}.sortedBy{it.title.lowercase()}
}

@Composable
internal fun MainActivity.OpenInstalled(request:String,mode:String,query:String,valid:()->Boolean,done:(String)->Unit){
    var choices by remember(request){mutableStateOf<List<Entry>?>(null)}
    var search by remember(request){mutableStateOf("")}
    var ambiguous by remember(request){mutableStateOf(false)}
    var review by remember(request,mode,query){mutableStateOf<Entry?>(null)}
    fun launch(item:Entry,confirmed:Boolean=false){
        if(mode !in setOf("launch","settings","search")){done("Unsupported request.");return}
        if(mode=="search" && !confirmed){
            if(query.isBlank() || query.length>200){done("Invalid search.");return}
            review=item
            return
        }
        if(!valid() || !lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)){
            done("Open Lena and ask again.")
            return
        }
        val message=runCatching{
            when(mode){
                "settings"->startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.fromParts("package",item.component.packageName,null)))
                "search"->startActivity(Intent(Intent.ACTION_SEARCH)
                    .setPackage(item.component.packageName).putExtra(SearchManager.QUERY,query))
                else->startActivity(Intent.makeMainActivity(item.component))
            }
            "Opening "+item.title+"."
        }.getOrElse{
            if(mode=="search")"Search unavailable in "+item.title+". Open the app and search manually."
            else "Android could not open "+item.title+"."
        }
        done(message)
    }
    LaunchedEffect(request){
        val all=withContext(Dispatchers.IO){runCatching{launchers()}.getOrDefault(emptyList())}
        if(!valid())return@LaunchedEffect
        val wanted=keyFor(request)
        val exact=all.filter{it.title.equals(request,true)}
        val matches=exact.ifEmpty{
            all.filter{wanted.isNotEmpty() && keyFor(it.title)==wanted}
        }.ifEmpty{
            all.filter{it.component.packageName==Inbox.sources[request]}
        }
        when{
            matches.size==1->launch(matches.single())
            all.isEmpty()->done("Android did not return any launchable apps.")
            else->{
                ambiguous=matches.size>1
                choices=matches.ifEmpty{all.sortedByDescending{keyFor(it.title).contains(wanted)}}
            }
        }
    }
    review?.let{item->
        AlertDialog(onDismissRequest={done("Cancelled.")},
            title={Text("Search "+item.title+"?")},
            text={Text(item.component.packageName+" will receive this search and may use the internet.\\n\\n"+query)},
            confirmButton={TextButton({review=null;launch(item,true)}){Text("Search")}},
            dismissButton={TextButton({done("Cancelled.")}){Text("Cancel")}})
        return
    }
    choices?.let{apps->
        AlertDialog(onDismissRequest={done("Cancelled.")},
            title={Text(if(ambiguous)"Which $request?" else "Choose an installed app")},
            text={Column{
                if(!ambiguous)Text("No exact match for “$request”.")
                OutlinedTextField(search,{search=it},label={Text("Search apps")},singleLine=true)
                LazyColumn(Modifier.heightIn(max=340.dp)){
                    items(apps.filter{keyFor(it.title).contains(keyFor(search)) || it.component.packageName.contains(search,true)}){item->
                        TextButton({launch(item)},Modifier.fillMaxWidth()){
                            Column(Modifier.fillMaxWidth()){
                                Text(item.title)
                                Text(item.component.packageName,style=MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }},
            confirmButton={TextButton({done("Cancelled.")}){Text("Cancel")}})
    }
}
