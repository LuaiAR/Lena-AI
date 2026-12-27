package local.lena.mobile

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun Library(
    data: JSONObject,
    tasks: JSONArray,
    grants: Set<String>,
    alerts: Boolean,
    error: String,
    initialPage: String,
    toggle: (Boolean) -> Unit
) {
    var page by remember(initialPage) { mutableStateOf(initialPage) }
    val pages = listOf("Recent", "Projects", "Memory", "Tasks")
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        for (item in pages) ChoiceChip(item, page == item, { page = item })
    }
    val isTasks = page == "Tasks"
    if ((if (isTasks) "tasks" else "sync") !in grants) {
        GlassCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                GlyphBadge(if (isTasks) Glyph.Inbox else Glyph.Library, LenaViolet, 42.dp)
                Spacer(Modifier.width(12.dp))
                Column {
                    Text(page, style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Connect with desktop access to view ${page.lowercase()}.",
                        color = LenaMuted,
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            }
        }
        return
    }
    if (error.isNotBlank()) Banner(error, LenaDanger)
    if (isTasks) {
        GlassCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Task alerts", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Checks about every 15 minutes while your PC is reachable. Android may delay checks.",
                        color = LenaMuted,
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                Spacer(Modifier.width(10.dp))
                Switch(
                    checked = alerts,
                    onCheckedChange = toggle,
                    colors = SwitchDefaults.colors(
                        checkedThumbColor = Color(0xFF0B1220),
                        checkedTrackColor = LenaViolet,
                        uncheckedThumbColor = LenaMuted,
                        uncheckedTrackColor = Color.White.copy(alpha = 0.12f),
                        uncheckedBorderColor = Color.White.copy(alpha = 0.16f)
                    )
                )
            }
            if (alerts) {
                val context = LocalContext.current
                PillButton("Test notification", { postTaskAlert(context, true) }, leading = Glyph.Inbox)
            }
        }
    }
    val rows = if (isTasks) tasks else data.optJSONArray(page)
    when {
        rows == null -> GlassCard {
            Row(verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = LenaViolet)
                Spacer(Modifier.width(10.dp))
                Text("Syncing…", color = LenaMuted, style = MaterialTheme.typography.bodyMedium)
            }
        }
        rows.length() == 0 -> GlassCard {
            Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.fillMaxWidth().padding(vertical = 10.dp)) {
                GlyphBadge(if (isTasks) Glyph.Inbox else Glyph.Library, LenaMuted, 44.dp)
                Spacer(Modifier.height(10.dp))
                Text("Nothing here yet", color = LenaMuted, style = MaterialTheme.typography.bodyMedium)
            }
        }
        isTasks -> {
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(rows.length() - 1 - i)
                val status = row.optString("status")
                val done = status.equals("done", ignoreCase = true) || status.equals("completed", ignoreCase = true)
                GlassCard(padding = 14.dp) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        GlyphBadge(if (done) Glyph.Check else Glyph.File, if (done) LenaMint else LenaViolet, 36.dp)
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text(row.optString("title"), color = LenaText, style = MaterialTheme.typography.bodyMedium)
                            if (status.isNotBlank()) {
                                Text(
                                    status,
                                    color = if (done) LenaMint else LenaMuted,
                                    style = MaterialTheme.typography.labelSmall
                                )
                            }
                        }
                    }
                }
            }
        }
        else -> {
            for (i in 0 until rows.length()) {
                GlassCard(padding = 14.dp) {
                    Text(rows.getString(i), color = LenaText, style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
    }
}
