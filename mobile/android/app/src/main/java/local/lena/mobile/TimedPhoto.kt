@file:Suppress("DEPRECATION")
package local.lena.mobile

import android.content.ContentValues
import android.graphics.SurfaceTexture
import android.hardware.Camera
import android.os.Build
import android.provider.MediaStore
import android.view.Surface
import android.view.TextureView
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.*
import java.io.File
import kotlin.coroutines.resume

@Composable fun TimedPhoto(front:Boolean,finish:(String)->Unit){
    val context=LocalContext.current
    var surface by remember{mutableStateOf<SurfaceTexture?>(null)}
    var title by remember{mutableStateOf("Starting camera…")}
    var saving by remember{mutableStateOf(false)}
    AlertDialog(onDismissRequest={if(!saving)finish("Photo cancelled.")},
        title={Text(title)},text={
            AndroidView(modifier=Modifier.fillMaxWidth().height(330.dp),factory={
                TextureView(it).apply{
                    surfaceTextureListener=object:TextureView.SurfaceTextureListener{
                        override fun onSurfaceTextureAvailable(t:SurfaceTexture,w:Int,h:Int){surface=t}
                        override fun onSurfaceTextureSizeChanged(t:SurfaceTexture,w:Int,h:Int){}
                        override fun onSurfaceTextureUpdated(t:SurfaceTexture){}
                        override fun onSurfaceTextureDestroyed(t:SurfaceTexture):Boolean{surface=null;return true}
                    }
                }
            })
        },confirmButton={TextButton({finish("Photo cancelled.")},enabled=!saving){Text("Cancel")}})
    LaunchedEffect(surface){
        val texture=surface?:return@LaunchedEffect
        var device:Camera?=null
        try{
            val info=Camera.CameraInfo()
            val id=(0 until Camera.getNumberOfCameras()).first{
                Camera.getCameraInfo(it,info)
                info.facing==if(front)Camera.CameraInfo.CAMERA_FACING_FRONT else Camera.CameraInfo.CAMERA_FACING_BACK
            }
            val camera=Camera.open(id)
            device=camera
            val rotation=(context as android.app.Activity).windowManager.defaultDisplay.rotation
            val degrees=when(rotation){Surface.ROTATION_90->90;Surface.ROTATION_180->180;Surface.ROTATION_270->270;else->0}
            val angle=(info.orientation+(if(front)degrees else -degrees)+360)%360
            camera.setDisplayOrientation(if(front)(360-angle)%360 else angle)
            camera.parameters=camera.parameters.apply{
                setRotation(angle)
                if(supportedFocusModes.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE))
                    focusMode=Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE
                if(supportedFlashModes?.contains(Camera.Parameters.FLASH_MODE_OFF)==true)flashMode=Camera.Parameters.FLASH_MODE_OFF
            }
            camera.setPreviewTexture(texture)
            camera.startPreview()
            for(second in 3 downTo 1){title="Taking photo in "+second;delay(1000)}
            if(!(context as androidx.lifecycle.LifecycleOwner).lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)){
                finish("Photo cancelled.");return@LaunchedEffect
            }
            saving=true;title="Saving photo…"
            val bytes=withTimeoutOrNull(6000){
                suspendCancellableCoroutine<ByteArray>{continuation->
                    camera.takePicture(null,null,Camera.PictureCallback{jpeg,_->
                        if(continuation.isActive)continuation.resume(jpeg)
                    })
                }
            }?:error("Capture timeout")
            require(bytes.isNotEmpty())
            camera.release();device=null
            val result=withContext(Dispatchers.IO){
                val name="Lena-"+System.currentTimeMillis()+".jpg"
                if(Build.VERSION.SDK_INT>=29){
                    val resolver=context.contentResolver
                    val values=ContentValues().apply{
                        put(MediaStore.Images.Media.DISPLAY_NAME,name)
                        put(MediaStore.Images.Media.MIME_TYPE,"image/jpeg")
                        put(MediaStore.Images.Media.RELATIVE_PATH,"Pictures/Lena")
                        put(MediaStore.Images.Media.IS_PENDING,1)
                    }
                    val uri=checkNotNull(resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,values))
                    try{
                        checkNotNull(resolver.openOutputStream(uri)).use{it.write(bytes)}
                        values.clear();values.put(MediaStore.Images.Media.IS_PENDING,0)
                        check(resolver.update(uri,values,null,null)>0)
                    }catch(e:Exception){resolver.delete(uri,null,null);throw e}
                    "Photo saved in Pictures/Lena."
                }else{
                    val folder = context.getExternalFilesDir("Pictures") ?: File(context.filesDir, "Pictures")
                    check(folder.isDirectory || folder.mkdirs())
                    File(folder, name).writeBytes(bytes)
                    "Photo saved in Lena's app pictures folder."
                }
            }
            finish(result)
        }catch(e:CancellationException){throw e}
        catch(_:Exception){finish("Photo capture failed. Check camera availability.")}
        finally{device?.release()}
    }
}
