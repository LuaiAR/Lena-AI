package local.lena.mobile

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.SystemClock
import android.provider.Settings
import android.view.KeyEvent
import android.view.accessibility.AccessibilityEvent
import android.widget.Toast

/**
 * Optional user-enabled shortcut: two quick Volume Down presses open Lena in Talk
 * and start one voice turn. It never reads screen content or any other key.
 */
class VolumeLenaService : AccessibilityService() {
    private var lastVolumeDown = 0L
    private var swallowUp = false

    override fun onServiceConnected() {
        super.onServiceConnected()
        runCatching {
            val info = serviceInfo ?: return
            info.flags = info.flags or AccessibilityServiceInfo.FLAG_REQUEST_FILTER_KEY_EVENTS
            setServiceInfo(info)
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit

    override fun onInterrupt() = Unit

    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode != KeyEvent.KEYCODE_VOLUME_DOWN) return false
        when (event.action) {
            KeyEvent.ACTION_DOWN -> {
                if (swallowUp) return true
                if (event.repeatCount > 0) return false
                val now = SystemClock.uptimeMillis()
                if (lastVolumeDown > 0L && now - lastVolumeDown in 0..DOUBLE_MS) {
                    lastVolumeDown = 0L
                    swallowUp = true
                    openVoice()
                    return true
                }
                lastVolumeDown = now
                return false
            }
            KeyEvent.ACTION_UP -> {
                if (swallowUp) {
                    swallowUp = false
                    return true
                }
                return false
            }
        }
        return false
    }

    private fun openVoice() {
        val keyguard=getSystemService(android.app.KeyguardManager::class.java)
        val locked=keyguard.isKeyguardLocked || keyguard.isDeviceLocked ||
            !getSystemService(android.os.PowerManager::class.java).isInteractive
        val token = java.util.UUID.randomUUID().toString()
        pending = token to SystemClock.elapsedRealtime()
        val intent = Intent(this, if(locked) LockedVoiceActivity::class.java else MainActivity::class.java)
            .setAction(ACTION_VOICE)
            .addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or
                    Intent.FLAG_ACTIVITY_SINGLE_TOP or
                    Intent.FLAG_ACTIVITY_CLEAR_TOP
            )
            .putExtra(EXTRA_VOICE, token)
        runCatching { startActivity(intent) }.onFailure {
            runCatching {
                Toast.makeText(this, "Open Lena to use the Volume Down shortcut.", Toast.LENGTH_SHORT).show()
            }
        }
    }

    companion object {
        private var pending: Pair<String,Long>? = null
        fun consume(context: Context, intent: Intent): Boolean {
            val request = pending ?: return false
            if (intent.action != ACTION_VOICE || intent.getStringExtra(EXTRA_VOICE) != request.first) return false
            pending = null
            intent.removeExtra(EXTRA_VOICE)
            return SystemClock.elapsedRealtime() - request.second in 0L..5000L &&
                (context is LockedVoiceActivity || !context.getSystemService(android.app.KeyguardManager::class.java).isDeviceLocked)
        }
        const val ACTION_VOICE = "local.lena.mobile.action.VOICE"
        const val EXTRA_VOICE = "voice"
        private const val DOUBLE_MS = 400L

        fun isEnabled(context: Context): Boolean {
            val expected = ComponentName(context, VolumeLenaService::class.java)
            val enabled = Settings.Secure.getString(
                context.contentResolver,
                Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
            ).orEmpty()
            return enabled.split(':').any { raw ->
                ComponentName.unflattenFromString(raw.trim()) == expected
            }
        }
    }
}
