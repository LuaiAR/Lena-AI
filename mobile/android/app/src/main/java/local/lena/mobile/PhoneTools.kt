package local.lena.mobile

import android.content.Intent
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.graphics.Matrix
import android.net.Uri
import android.provider.MediaStore
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts.*
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import kotlinx.coroutines.*
import java.io.File

@Composable fun PhoneTools(openGallery:Boolean,onOpened:()->Unit){
    val context=LocalContext.current
    val resolver=context.contentResolver
    val scope=rememberCoroutineScope()
    val cache=File(context.cacheDir,"studio")
    var pending by rememberSaveable{mutableStateOf("")}
    var selected by rememberSaveable{mutableStateOf<Uri?>(null)}
    var preview by remember{mutableStateOf<Bitmap?>(null)}
    var rotation by rememberSaveable{mutableIntStateOf(0)}
    var square by rememberSaveable{mutableStateOf(false)}
    var message by remember{mutableStateOf("")}
    var saving by remember{mutableStateOf(false)}
    fun open(intent:Intent){
        runCatching{context.startActivity(intent)}.onFailure{message="No compatible app available"}
    }
    fun choose(uri:Uri?){
        if(uri==null)return
        rotation=0;square=false;selected=uri;message="";preview=null
    }
    val picker=rememberLauncherForActivityResult(PickVisualMedia()){choose(it)}
    LaunchedEffect(openGallery){
        if(openGallery){onOpened();picker.launch(PickVisualMediaRequest(PickVisualMedia.ImageOnly))}
    }
    val camera=rememberLauncherForActivityResult(TakePicture()){ok->
        val file=File(cache,pending)
        if(pending.isNotEmpty()){
            if(ok && file.length()>0)choose(FileProvider.getUriForFile(context,context.packageName+".studio",file))
            else file.delete()
        }
        pending=""
    }
    val export=rememberLauncherForActivityResult(CreateDocument("image/jpeg")){uri->
        val bitmap=preview
        if(uri!=null && bitmap!=null)scope.launch{
            saving=true
            message=withContext(Dispatchers.IO){
                runCatching{
                    check(resolver.openOutputStream(uri)?.use{bitmap.compress(Bitmap.CompressFormat.JPEG,94,it)}==true)
                    "Copy saved"
                }.getOrDefault("Could not save the copy")
            }
            saving=false
        }
    }
    LaunchedEffect(selected,rotation,square){
        val uri=selected?:return@LaunchedEffect
        preview=null
        val angle=rotation
        val crop=square
        preview=withContext(Dispatchers.IO){
            runCatching{
                val original=ImageDecoder.decodeBitmap(ImageDecoder.createSource(resolver,uri)){decoder,info,_->
                    val edge=maxOf(info.size.width,info.size.height)
                    decoder.setTargetSampleSize(maxOf(1,(edge+2047)/2048))
                    decoder.allocator=ImageDecoder.ALLOCATOR_SOFTWARE
                }
                val side=minOf(original.width,original.height)
                val width=if(crop)side else original.width
                val height=if(crop)side else original.height
                Bitmap.createBitmap(original,(original.width-width)/2,(original.height-height)/2,
                    width,height,Matrix().apply{postRotate(angle.toFloat())},true)
            }.getOrNull()
        }
        if(preview==null)message="Unable to open this image. Choose another."
    }
    fun launchCamera(){
        runCatching{
            cache.mkdirs()
            cache.listFiles()?.filter{it.name.startsWith("capture-") && it.lastModified()<System.currentTimeMillis()-86400000}
                ?.forEach{it.delete()}
            val file=File.createTempFile("capture-",".jpg",cache)
            pending=file.name
            camera.launch(FileProvider.getUriForFile(context,context.packageName+".studio",file))
        }.onFailure{message="Camera unavailable"}
    }
    val cameraAccess=rememberLauncherForActivityResult(RequestPermission()){
        if(it)launchCamera() else message="Camera permission declined"
    }
    fun pickPhoto(){picker.launch(PickVisualMediaRequest(PickVisualMedia.ImageOnly))}
    GlassCard{
        Row(verticalAlignment=Alignment.CenterVertically){
            GlyphBadge(Glyph.Tools,LenaViolet,44.dp)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)){
                Text("Photo studio",style=MaterialTheme.typography.titleMedium)
                Text("Edit on this phone. Save a JPEG copy up to 2048 px. Camera drafts are temporary.",color=LenaMuted,style=MaterialTheme.typography.bodySmall)
            }
        }
        Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)){
            PillButton("Camera",{cameraAccess.launch(android.Manifest.permission.CAMERA)},Modifier.weight(1f),enabled=!saving,primary=true,leading=Glyph.Tools)
            PillButton("Gallery",{pickPhoto()},Modifier.weight(1f),enabled=!saving,leading=Glyph.Library)
            PillButton("Video",{open(Intent(MediaStore.INTENT_ACTION_VIDEO_CAMERA))},Modifier.weight(1f),enabled=!saving,leading=Glyph.Mic)
        }
        if(message.isNotBlank())Banner(message,if(message.contains("saved",true))LenaMint else LenaAmber)
    }
    preview?.let{image->
        GlassCard(padding=10.dp){
            Image(
                image.asImageBitmap(),
                "Edited preview",
                Modifier.fillMaxWidth().heightIn(max=300.dp).clip(RoundedCornerShape(20.dp)),
                contentScale=ContentScale.Crop
            )
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)){
                PillButton("Rotate",{rotation=(rotation+90)%360},Modifier.weight(1f),enabled=!saving)
                PillButton(if(square)"Uncrop" else "Square",{square=!square},Modifier.weight(1f),enabled=!saving)
                PillButton("Clear",{selected=null;preview=null;message=""},Modifier.weight(1f),enabled=!saving,danger=true)
            }
            PillButton("Save copy to phone",{export.launch("Lena-photo.jpg")},Modifier.fillMaxWidth(),enabled=!saving,primary=true,leading=Glyph.Download)
        }
    }
    LocationPanel()
}
