package local.lena.mobile

import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private sealed class Bubble {
    data class User(val text: String) : Bubble()
    data class Assistant(val text: String) : Bubble()
    data class System(val text: String) : Bubble()
}

private fun parseTranscript(raw: String): List<Bubble> {
    val out = mutableListOf<Bubble>()
    var speaker = ""
    val current = StringBuilder()
    fun flush() {
        val text = current.toString().trim()
        if (text.isNotEmpty()) {
            out.add(
                when (speaker) {
                    "you" -> Bubble.User(text)
                    "lena" -> Bubble.Assistant(text)
                    else -> Bubble.System(text)
                }
            )
        }
        current.clear()
    }
    for (line in raw.split("\n")) {
        when {
            line.startsWith("You · ") -> {
                flush(); speaker = "you"; current.append(line.removePrefix("You · "))
            }
            line.startsWith("Lena · ") -> {
                flush(); speaker = "lena"; current.append(line.removePrefix("Lena · "))
            }
            line.isBlank() -> if (current.isNotEmpty()) current.append("\n")
            else -> {
                if (speaker.isEmpty()) {
                    flush(); speaker = "sys"; current.append(line)
                } else {
                    if (current.isNotEmpty()) current.append("\n")
                    current.append(line)
                }
            }
        }
    }
    flush()
    return out
}

@Composable
private fun Transcript(raw: String, modifier: Modifier = Modifier) {
    val scroll = rememberScrollState()
    LaunchedEffect(raw, scroll.maxValue) { scroll.scrollTo(scroll.maxValue) }
    Column(
        modifier = modifier.verticalScroll(scroll),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        for (bubble in parseTranscript(raw)) {
            when (bubble) {
                is Bubble.User -> Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    Text(
                        bubble.text,
                        color = LenaText,
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier
                            .widthIn(max = 304.dp)
                            .clip(RoundedCornerShape(22.dp, 22.dp, 8.dp, 22.dp))
                            .background(Color(0xFF3B2E68))
                            .border(1.dp, Color.White.copy(alpha = 0.1f), RoundedCornerShape(22.dp, 22.dp, 8.dp, 22.dp))
                            .padding(horizontal = 14.dp, vertical = 11.dp)
                    )
                }
                is Bubble.Assistant -> Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.Start,
                    verticalAlignment = Alignment.Top
                ) {
                    Box(
                        Modifier
                            .padding(top = 3.dp)
                            .size(22.dp)
                            .clip(CircleShape)
                            .background(
                                Brush.radialGradient(
                                    listOf(Color.White, Color(0xFFC4B5FD), Color(0xFF6D28D9), Color.Transparent)
                                )
                            )
                            .border(1.dp, Color.White.copy(alpha = 0.18f), CircleShape)
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(
                        bubble.text,
                        color = LenaText,
                        style = MaterialTheme.typography.bodyLarge,
                        fontWeight = FontWeight.Normal,
                        modifier = Modifier.widthIn(max = 310.dp).padding(top = 2.dp)
                    )
                }
                is Bubble.System -> Text(
                    bubble.text,
                    color = LenaMuted,
                    style = MaterialTheme.typography.bodySmall,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp)
                )
            }
        }
    }
}

@Composable
fun AssistantHome(
    modifier: Modifier = Modifier,
    transcript: String,
    text: String,
    editText: (String) -> Unit,
    grants: Set<String>,
    listening: Boolean,
    busy: Boolean,
    talking: Boolean,
    hands: Boolean,
    power: Float,
    panel: String,
    onOrb: () -> Unit,
    onHands: () -> Unit,
    onStop: () -> Unit,
    onClear: () -> Unit,
    onSend: () -> Unit
) {
    val hasLog = transcript.isNotBlank()
    val orbSize by animateDpAsState(if (hasLog) 132.dp else 236.dp, tween(420), label = "orb-size")
    val voice = "voice" in grants
    val chat = "chat" in grants
    val noVoiceAccess = !voice && !chat
    val stateTitle = when {
        listening -> if (hands) "Listening" else "Listening…"
        busy -> "Thinking…"
        talking -> "Speaking"
        hands -> "Hands-free"
        noVoiceAccess && grants.isEmpty() -> "Not connected"
        noVoiceAccess -> "No voice access"
        !hasLog -> "What can I help with?"
        else -> "Ready"
    }
    val stateHint = when {
        listening -> if (hands) "Just speak, then pause. Tap the orb to finish." else "Tap the orb when you are done."
        busy -> "Lena is working on it. Tap the orb to interrupt."
        talking -> "Tap the orb to interrupt."
        hands -> "Just start speaking. Tap the orb or End to stop."
        !voice && chat -> "Voice is not granted for this phone. Type a message below."
        noVoiceAccess && grants.isEmpty() -> "Connect to your paired desktop or grant voice access to talk."
        noVoiceAccess -> "This phone has ${grants.joinToString(", ")} access. Open a panel below, or grant voice and chat on your desktop."
        !hasLog -> "Tap the orb to speak, or type a message below."
        else -> "Tap the orb to talk again."
    }
    val stateTone = when {
        listening || hands -> LenaMint
        busy -> LenaViolet
        talking -> LenaPink
        else -> LenaMuted
    }
    val orb: @Composable (Dp) -> Unit = { size ->
        LenaOrb(
            modifier = Modifier.size(size),
            level = power,
            listening = listening,
            busy = busy,
            talking = talking,
            hands = hands,
            onClick = onOrb
        )
    }

    Column(modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            if (!hasLog) {
                Column(
                    Modifier.fillMaxSize().padding(horizontal = 22.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center
                ) {
                    orb(orbSize)
                    Spacer(Modifier.height(18.dp))
                    Text(
                        stateTitle,
                        color = if (listening || busy || talking || hands) stateTone else LenaText,
                        style = MaterialTheme.typography.headlineMedium,
                        textAlign = TextAlign.Center
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        stateHint,
                        color = LenaMuted,
                        style = MaterialTheme.typography.bodyMedium,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.widthIn(max = 310.dp)
                    )
                    if (panel.isNotBlank()) {
                        Spacer(Modifier.height(14.dp))
                        Box(Modifier.widthIn(max = 330.dp)) { Banner(panel, stateTone.takeIf { listening || busy || talking } ?: LenaViolet) }
                    }
                }
            } else {
                Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
                    Box(Modifier.padding(top = 2.dp), contentAlignment = Alignment.Center) { orb(orbSize) }
                    Text(
                        stateTitle,
                        color = stateTone,
                        style = MaterialTheme.typography.labelMedium,
                        letterSpacing = 1.4.sp,
                        modifier = Modifier.padding(top = 2.dp, bottom = if (panel.isBlank()) 8.dp else 4.dp)
                    )
                    if (panel.isNotBlank()) {
                        Box(Modifier.padding(horizontal = 18.dp).padding(bottom = 6.dp)) {
                            Banner(panel, stateTone.takeIf { listening || busy || talking } ?: LenaViolet)
                        }
                    }
                    Transcript(transcript, Modifier.weight(1f).fillMaxWidth().padding(horizontal = 18.dp))
                    Spacer(Modifier.height(6.dp))
                }
            }
        }

        Column(
            Modifier.fillMaxWidth().padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(9.dp)
        ) {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically
            ) {
                when {
                    listening -> {
                        PillButton("Finish", onOrb, primary = true, leading = Glyph.Check)
                        Spacer(Modifier.width(8.dp))
                        PillButton("Cancel", onStop, danger = true, leading = Glyph.Stop)
                    }
                    busy || talking -> {
                        PillButton("Interrupt", onStop, danger = true, leading = Glyph.Stop)
                    }
                    hands -> {
                        PillButton("End hands-free", onStop, danger = true, leading = Glyph.Stop)
                    }
                    else -> {
                        PillButton(
                            "Hands-free",
                            onHands,
                            primary = false,
                            enabled = voice && !busy && !listening,
                            leading = Glyph.Wave
                        )
                        if (hasLog) {
                            Spacer(Modifier.width(8.dp))
                            PillButton("Clear", onClear, enabled = !busy && !listening)
                        }
                    }
                }
            }
            Row(
                Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(9.dp)
            ) {
                LenaTextField(
                    value = text,
                    onValueChange = { editText(it.take(2000)) },
                    modifier = Modifier.weight(1f),
                    placeholder = if (chat) "Ask Lena…" else "Chat not granted for this phone",
                    singleLine = true
                )
                val canSend = chat && text.isNotBlank() && !busy && !listening && !hands
                IconButtonCircle(
                    glyph = Glyph.Send,
                    onClick = onSend,
                    enabled = canSend,
                    tint = if (canSend) Color(0xFF0B1220) else LenaMuted,
                    background = if (canSend) LenaViolet else Color.White.copy(alpha = 0.06f),
                    size = 48.dp,
                    description = "Send message"
                )
            }
            Spacer(Modifier.height(2.dp))
        }
    }
}
