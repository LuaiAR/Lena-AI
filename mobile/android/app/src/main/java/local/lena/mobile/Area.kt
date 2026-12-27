package local.lena.mobile

import android.content.Context
import android.location.Address
import android.location.Geocoder
import android.location.Location
import android.os.Build
import kotlinx.coroutines.*
import java.util.Locale
import kotlin.coroutines.resume

@Suppress("DEPRECATION")
internal suspend fun spokenArea(context:Context,fix:Location):String?{
    if(!Geocoder.isPresent())return null
    val decoder=Geocoder(context.applicationContext,Locale.ENGLISH)
    val address=try{
        withTimeoutOrNull(7000){
            if(Build.VERSION.SDK_INT>=33){
                suspendCancellableCoroutine<Address?>{continuation->
                    decoder.getFromLocation(fix.latitude,fix.longitude,1,object:Geocoder.GeocodeListener{
                        override fun onGeocode(addresses:MutableList<Address>){
                            if(continuation.isActive)continuation.resume(addresses.firstOrNull())
                        }
                        override fun onError(message:String?){
                            if(continuation.isActive)continuation.resume(null)
                        }
                    })
                }
            }else withContext(Dispatchers.IO){
                decoder.getFromLocation(fix.latitude,fix.longitude,1)?.firstOrNull()
            }
        }
    }catch(e:CancellationException){throw e}
    catch(_:Exception){null}?:return null
    val parts=listOfNotNull(
        address.thoroughfare?.takeIf{fix.hasAccuracy() && fix.accuracy<=100},
        address.subLocality?.takeIf{fix.accuracy<=1500},
        address.locality,address.subAdminArea,address.adminArea
    ).map{it.trim()}.filter{it.isNotEmpty() && it.any(Char::isLetter) &&
        !it.contains('+') && it.none{ch->ch in "<>{}[]"}}
        .distinctBy{it.lowercase(Locale.ROOT)}
    return parts.take(3).joinToString(", ").take(140).ifBlank{null}
}
