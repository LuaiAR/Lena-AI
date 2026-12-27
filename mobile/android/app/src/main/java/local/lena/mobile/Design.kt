package local.lena.mobile

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.graphics.withTranslation
import kotlin.math.min
import kotlin.math.sin

val LenaBg = Color(0xFF05060C)
val LenaPanel = Color(0xFF121424)
val LenaViolet = Color(0xFFA78BFA)
val LenaBlue = Color(0xFF7DA6FF)
val LenaCyan = Color(0xFF67E8F9)
val LenaMint = Color(0xFF5EEAD4)
val LenaPink = Color(0xFFF0ABFC)
val LenaText = Color(0xFFF5F3FF)
val LenaMuted = Color(0xFF9CA3BA)
val LenaDanger = Color(0xFFFF8098)
val LenaAmber = Color(0xFFFBBF24)

enum class Glyph {
    Orb, Library, Tools, More, Mic, Send, Stop, Close, Back, Chevron, Wave,
    Keyboard, Link, Draft, Inbox, File, Device, Bolt, Core, Lock, Check, Download
}

@Composable
fun LenaTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = LenaViolet,
            onPrimary = Color(0xFF140B2E),
            primaryContainer = Color(0xFF382A66),
            onPrimaryContainer = LenaText,
            secondary = LenaMint,
            onSecondary = Color(0xFF04201C),
            secondaryContainer = Color(0xFF163A37),
            onSecondaryContainer = LenaText,
            tertiary = LenaCyan,
            background = LenaBg,
            onBackground = LenaText,
            surface = LenaPanel,
            onSurface = LenaText,
            surfaceVariant = Color(0xFF1A1D33),
            onSurfaceVariant = LenaMuted,
            outline = Color(0xFF3B4160),
            error = LenaDanger,
            onError = Color(0xFF2A0810)
        ),
        shapes = Shapes(
            extraSmall = RoundedCornerShape(10.dp),
            small = RoundedCornerShape(14.dp),
            medium = RoundedCornerShape(20.dp),
            large = RoundedCornerShape(26.dp),
            extraLarge = RoundedCornerShape(30.dp)
        ),
        typography = Typography(
            headlineLarge = TextStyle(fontSize = 30.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.5).sp),
            headlineMedium = TextStyle(fontSize = 25.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.35).sp),
            titleLarge = TextStyle(fontSize = 20.sp, fontWeight = FontWeight.SemiBold),
            titleMedium = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.SemiBold),
            titleSmall = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.SemiBold),
            bodyLarge = TextStyle(fontSize = 16.sp, lineHeight = 24.sp),
            bodyMedium = TextStyle(fontSize = 14.sp, lineHeight = 20.sp),
            bodySmall = TextStyle(fontSize = 12.sp, lineHeight = 17.sp),
            labelLarge = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.Medium),
            labelMedium = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.2.sp),
            labelSmall = TextStyle(fontSize = 10.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.4.sp)
        ),
        content = content
    )
}

@Composable
fun AmbientBackground(modifier: Modifier = Modifier) {
    val move by rememberInfiniteTransition(label = "ambient").animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(15000, easing = LinearEasing), RepeatMode.Reverse),
        label = "ambient-drift"
    )
    Canvas(modifier.fillMaxSize()) {
        val w = size.width
        val h = size.height
        drawRect(Color(0xFF05060C))
        val p1 = Offset(w * (0.08f + 0.10f * move), h * (0.08f + 0.04f * move))
        drawCircle(
            Brush.radialGradient(
                listOf(Color(0xFF5B3FD6).copy(alpha = 0.42f), Color(0xFF3B2A9E).copy(alpha = 0.14f), Color.Transparent),
                center = p1,
                radius = w * 1.0f
            ),
            radius = w * 1.0f,
            center = p1
        )
        val p2 = Offset(w * (0.96f - 0.16f * move), h * (0.46f + 0.10f * move))
        drawCircle(
            Brush.radialGradient(
                listOf(Color(0xFF0EA5A5).copy(alpha = 0.20f), Color.Transparent),
                center = p2,
                radius = w * 0.80f
            ),
            radius = w * 0.80f,
            center = p2
        )
        val p3 = Offset(w * (0.42f + 0.18f * move), h * (0.98f - 0.05f * move))
        drawCircle(
            Brush.radialGradient(
                listOf(Color(0xFFB23A8E).copy(alpha = 0.16f), Color.Transparent),
                center = p3,
                radius = w * 0.82f
            ),
            radius = w * 0.82f,
            center = p3
        )
        for (i in 0 until 22) {
            val x = ((i * 173 + 41) % 997) / 997f * w
            val y = ((i * 293 + 17) % 991) / 991f * h * 0.9f
            val twinkle = 0.5f + 0.5f * sin((move * 6.283f + i).toDouble()).toFloat()
            drawCircle(Color.White.copy(alpha = 0.05f + 0.09f * twinkle), radius = (i % 3 + 1) * 1.15f, center = Offset(x, y))
        }
    }
}

@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    padding: Dp = 16.dp,
    background: Color = Color.White.copy(alpha = 0.055f),
    borderColor: Color = Color.White.copy(alpha = 0.09f),
    content: @Composable ColumnScope.() -> Unit
) {
    val shape = RoundedCornerShape(26.dp)
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(shape)
            .background(background)
            .border(1.dp, borderColor, shape)
            .padding(padding),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        content = content
    )
}

@Composable
fun PillButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    primary: Boolean = false,
    danger: Boolean = false,
    leading: Glyph? = null
) {
    val shape = RoundedCornerShape(50)
    val brush = when {
        primary -> Brush.horizontalGradient(listOf(Color(0xFFB49BFF), Color(0xFF8FA8FF), Color(0xFF6EE7D8)))
        else -> Brush.horizontalGradient(listOf(Color.White.copy(alpha = 0.085f), Color.White.copy(alpha = 0.055f)))
    }
    val foreground = when {
        primary -> Color(0xFF08101F)
        danger -> LenaDanger
        else -> LenaText
    }
    Row(
        modifier = modifier
            .heightIn(min = 44.dp)
            .alpha(if (enabled) 1f else 0.38f)
            .clip(shape)
            .background(brush, shape)
            .border(
                1.dp,
                when {
                    primary -> Color.Transparent
                    danger -> LenaDanger.copy(alpha = 0.45f)
                    else -> Color.White.copy(alpha = 0.12f)
                },
                shape
            )
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = Alignment.CenterVertically
    ) {
        if (leading != null) {
            LenaGlyph(leading, Modifier.size(17.dp), foreground)
            Spacer(Modifier.width(7.dp))
        }
        Text(
            text,
            color = foreground,
            style = MaterialTheme.typography.labelLarge,
            fontWeight = if (primary) FontWeight.SemiBold else FontWeight.Medium,
            textAlign = TextAlign.Center,
            maxLines = 2
        )
    }
}

@Composable
fun IconButtonCircle(
    glyph: Glyph,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    tint: Color = LenaText,
    background: Color = Color.White.copy(alpha = 0.07f),
    size: Dp = 44.dp,
    description: String = ""
) {
    Box(
        modifier = modifier
            .size(size)
            .alpha(if (enabled) 1f else 0.36f)
            .clip(CircleShape)
            .background(background)
            .border(1.dp, Color.White.copy(alpha = 0.11f), CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { if (description.isNotEmpty()) contentDescription = description },
        contentAlignment = Alignment.Center
    ) {
        LenaGlyph(glyph, Modifier.size(size * 0.44f), tint)
    }
}

@Composable
fun LenaTextField(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    placeholder: String = "",
    label: String? = null,
    enabled: Boolean = true,
    singleLine: Boolean = false,
    maxLines: Int = 6,
    minLines: Int = 1,
    password: Boolean = false,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default
) {
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        modifier = modifier.fillMaxWidth(),
        enabled = enabled,
        singleLine = singleLine,
        minLines = if (singleLine) 1 else minLines,
        maxLines = if (singleLine) 1 else maxLines,
        textStyle = MaterialTheme.typography.bodyMedium.copy(color = LenaText),
        placeholder = if (placeholder.isNotEmpty()) {
            { Text(placeholder, color = LenaMuted.copy(alpha = 0.72f)) }
        } else null,
        label = if (label != null) {
            { Text(label, color = LenaMuted) }
        } else null,
        visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = keyboardOptions,
        shape = RoundedCornerShape(20.dp),
        colors = OutlinedTextFieldDefaults.colors(
            focusedTextColor = LenaText,
            unfocusedTextColor = LenaText,
            disabledTextColor = LenaMuted,
            focusedContainerColor = Color.White.copy(alpha = 0.055f),
            unfocusedContainerColor = Color.White.copy(alpha = 0.04f),
            disabledContainerColor = Color.White.copy(alpha = 0.02f),
            focusedBorderColor = LenaViolet.copy(alpha = 0.9f),
            unfocusedBorderColor = Color.White.copy(alpha = 0.12f),
            disabledBorderColor = Color.White.copy(alpha = 0.06f),
            cursorColor = LenaViolet,
            focusedLabelColor = LenaViolet,
            unfocusedLabelColor = LenaMuted,
            disabledLabelColor = LenaMuted.copy(alpha = 0.5f),
            focusedPlaceholderColor = LenaMuted,
            unfocusedPlaceholderColor = LenaMuted
        )
    )
}

@Composable
fun ChoiceChip(
    text: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true
) {
    val shape = RoundedCornerShape(50)
    Box(
        modifier = modifier
            .alpha(if (enabled) 1f else 0.4f)
            .clip(shape)
            .background(if (selected) LenaViolet.copy(alpha = 0.22f) else Color.White.copy(alpha = 0.055f))
            .border(1.dp, if (selected) LenaViolet.copy(alpha = 0.75f) else Color.White.copy(alpha = 0.1f), shape)
            .clickable(enabled = enabled, role = Role.RadioButton, onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 9.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(text, color = if (selected) LenaText else LenaMuted, style = MaterialTheme.typography.labelMedium, maxLines = 1)
    }
}

@Composable
fun InfoRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.Top) {
        Text(label, color = LenaMuted, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(0.36f))
        Text(
            value,
            color = LenaText,
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.weight(0.64f),
            textAlign = TextAlign.End
        )
    }
}

@Composable
fun Banner(text: String, tone: Color = LenaViolet) {
    if (text.isBlank()) return
    val shape = RoundedCornerShape(18.dp)
    Text(
        text,
        color = if (tone == LenaViolet) LenaText else tone,
        style = MaterialTheme.typography.bodySmall,
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(tone.copy(alpha = 0.12f))
            .border(1.dp, tone.copy(alpha = 0.28f), shape)
            .padding(horizontal = 14.dp, vertical = 10.dp)
    )
}

@Composable
fun StatusPill(status: String, onClick: () -> Unit) {
    val tone = when (status) {
        "Connected" -> LenaMint
        "Connecting" -> LenaAmber
        else -> LenaMuted
    }
    val shape = RoundedCornerShape(50)
    Row(
        modifier = Modifier
            .clip(shape)
            .background(Color.White.copy(alpha = 0.06f))
            .border(1.dp, Color.White.copy(alpha = 0.1f), shape)
            .clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = 11.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        Box(Modifier.size(7.dp).clip(CircleShape).background(tone))
        Text(status, color = tone, style = MaterialTheme.typography.labelSmall, maxLines = 1)
    }
}

@Composable
fun AssistantTopBar(status: String, onStatus: () -> Unit, onMore: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier
                    .size(26.dp)
                    .clip(CircleShape)
                    .background(
                        Brush.radialGradient(
                            listOf(Color.White, Color(0xFFC4B5FD), Color(0xFF6D28D9), Color.Transparent)
                        )
                    )
                    .border(1.dp, Color.White.copy(alpha = 0.18f), CircleShape)
            )
            Spacer(Modifier.width(10.dp))
            Text("LENA", color = LenaText, style = MaterialTheme.typography.titleSmall, letterSpacing = 3.sp)
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            StatusPill(status, onStatus)
            IconButtonCircle(Glyph.More, onMore, size = 38.dp, description = "Open menu")
        }
    }
}

@Composable
fun PanelTopBar(
    title: String,
    subtitle: String?,
    status: String,
    onBack: () -> Unit,
    onStatus: () -> Unit
) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        IconButtonCircle(Glyph.Back, onBack, size = 40.dp, description = "Back to assistant")
        Column(Modifier.weight(1f)) {
            Text(
                title,
                color = LenaText,
                style = MaterialTheme.typography.titleLarge,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            if (!subtitle.isNullOrBlank()) {
                Text(
                    subtitle,
                    color = LenaMuted,
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
        }
        StatusPill(status, onStatus)
    }
}

private data class DockItem(val route: String, val label: String, val glyph: Glyph)

@Composable
fun DockBar(current: String, onSelect: (String) -> Unit, onMore: () -> Unit) {
    val items = listOf(
        DockItem("Talk", "Home", Glyph.Orb),
        DockItem("Library", "Library", Glyph.Library),
        DockItem("Tools", "Studio", Glyph.Tools),
    )
    val moreActive = current !in setOf("Talk", "Library", "Tools")
    val shape = RoundedCornerShape(30.dp)
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 14.dp, vertical = 6.dp)
            .clip(shape)
            .background(Color(0xE6111422))
            .border(1.dp, Color.White.copy(alpha = 0.1f), shape)
            .padding(6.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp)
    ) {
        for (item in items) {
            DockButton(item.label, item.glyph, current == item.route, Modifier.weight(1f)) { onSelect(item.route) }
        }
        DockButton("More", Glyph.More, moreActive, Modifier.weight(1f), onMore)
    }
}

@Composable
private fun DockButton(
    label: String,
    glyph: Glyph,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val shape = RoundedCornerShape(22.dp)
    Column(
        modifier = modifier
            .clip(shape)
            .background(if (selected) Color.White.copy(alpha = 0.11f) else Color.Transparent)
            .clickable(role = Role.Tab, onClick = onClick)
            .padding(vertical = 7.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(3.dp)
    ) {
        LenaGlyph(glyph, Modifier.size(21.dp), if (selected) LenaText else LenaMuted)
        Text(label, color = if (selected) LenaText else LenaMuted, style = MaterialTheme.typography.labelSmall, maxLines = 1)
    }
}

private data class ModuleItem(val route: String, val title: String, val subtitle: String, val glyph: Glyph)

@Composable
fun MoreSheet(visible: Boolean, current: String, onSelect: (String) -> Unit, onDismiss: () -> Unit) {
    if (!visible) return
    val modules = listOf(
        ModuleItem("Cards", "Cards", "Your Neural Core dashboard", Glyph.Core),
        ModuleItem("Connect", "Connect", "Pair or reconnect", Glyph.Link),
        ModuleItem("Drafts", "Drafts", "Write before sharing", Glyph.Draft),
        ModuleItem("Files", "Files", "Send encrypted text to your PC", Glyph.File),
        ModuleItem("Inbox", "Alerts", "Optional notification summaries", Glyph.Inbox),
        ModuleItem("Privacy", "Privacy", "Permissions, phone info and unpair", Glyph.Lock)
    )
    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.58f))
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onDismiss)
    ) {
        Column(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(horizontal = 14.dp, vertical = 10.dp)
                .clip(RoundedCornerShape(30.dp))
                .background(Color(0xF5121424))
                .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(30.dp))
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) {}
                .padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                Column(Modifier.weight(1f)) {
                    Text("More", style = MaterialTheme.typography.titleLarge)
                    Text("Tools and settings for this phone", color = LenaMuted, style = MaterialTheme.typography.bodySmall)
                }
                IconButtonCircle(Glyph.Close, onDismiss, size = 38.dp, description = "Close menu")
            }
            for (row in modules.chunked(2)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    for (m in row) {
                        val selected = current == m.route
                        val shape = RoundedCornerShape(20.dp)
                        Row(
                            modifier = Modifier
                                .weight(1f)
                                .clip(shape)
                                .background(if (selected) LenaViolet.copy(alpha = 0.18f) else Color.White.copy(alpha = 0.055f))
                                .border(1.dp, if (selected) LenaViolet.copy(alpha = 0.55f) else Color.White.copy(alpha = 0.08f), shape)
                                .clickable(role = Role.Button) { onSelect(m.route) }
                                .padding(11.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            GlyphBadge(m.glyph, if (selected) LenaText else LenaViolet, 36.dp)
                            Spacer(Modifier.width(8.dp))
                            Column(Modifier.weight(1f)) {
                                Text(m.title, style = MaterialTheme.typography.titleSmall, maxLines = 1)
                                Text(
                                    m.subtitle,
                                    color = LenaMuted,
                                    style = MaterialTheme.typography.labelSmall,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                    }
                    if (row.size == 1) Spacer(Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
fun GlyphBadge(glyph: Glyph, tint: Color = LenaViolet, size: Dp = 40.dp) {
    Box(
        Modifier
            .size(size)
            .clip(CircleShape)
            .background(tint.copy(alpha = 0.14f))
            .border(1.dp, tint.copy(alpha = 0.26f), CircleShape),
        contentAlignment = Alignment.Center
    ) {
        LenaGlyph(glyph, Modifier.size(size * 0.5f), tint)
    }
}

@Composable
fun LenaOrb(
    modifier: Modifier = Modifier,
    level: Float,
    listening: Boolean,
    busy: Boolean = false,
    talking: Boolean = false,
    hands: Boolean = false,
    onClick: (() -> Unit)? = null
) {
    val phase = rememberInfiniteTransition(label = "orb").animateFloat(
        0f, 1f, infiniteRepeatable(tween(18000, easing = LinearEasing)), label = "orbit"
    )
    val amplitude = animateFloatAsState(
        if (listening || talking) level.coerceIn(0f, 1f) else 0f,
        tween(110), label = "voice energy"
    )
    val colors = when {
        talking -> 0xffff96eb.toInt() to 0xff965aff.toInt()
        busy -> 0xff9babff.toInt() to 0xff6366ff.toInt()
        listening || hands -> 0xff41ffda.toInt() to 0xff389aff.toInt()
        else -> 0xff49eeff.toInt() to 0xffbd5aff.toInt()
    }
    val renderer = remember(colors) { OrbRenderer(colors.first, colors.second) }
    val description = when {
        listening -> "Listening. Tap to finish."
        talking -> "Lena is speaking. Tap to interrupt."
        busy -> "Lena is thinking. Tap to interrupt."
        hands -> "Hands-free is on. Tap to end."
        else -> "Talk to Lena"
    }
    val control = if (onClick == null) modifier else modifier
        .semantics { contentDescription = description }
        .clickable(role = Role.Button, onClick = onClick)
    Canvas(control) {
        val diameter = size.minDimension
        if (diameter > 0f) drawIntoCanvas { canvas ->
            canvas.nativeCanvas.withTranslation((size.width - diameter) / 2f, (size.height - diameter) / 2f) {
                renderer.draw(this, diameter, phase.value, amplitude.value, busy && !talking)
            }
        }
    }
}

@Composable
fun LenaGlyph(
    kind: Glyph,
    modifier: Modifier = Modifier,
    tint: Color = LenaText,
    stroke: Float = 1.9f
) {
    Canvas(modifier) {
        val s = min(size.width, size.height)
        val cx = size.width / 2f
        val cy = size.height / 2f
        val sw = stroke.dp.toPx().coerceAtMost(s * 0.16f)
        val style = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
        fun x(v: Float) = cx + (v - 0.5f) * s
        fun y(v: Float) = cy + (v - 0.5f) * s
        fun pt(a: Float, b: Float) = Offset(x(a), y(b))
        fun line(ax: Float, ay: Float, bx: Float, by: Float, width: Float = sw) =
            drawLine(tint, pt(ax, ay), pt(bx, by), strokeWidth = width, cap = StrokeCap.Round)
        fun ring(ax: Float, ay: Float, r: Float, fill: Boolean = false) {
            drawCircle(tint, radius = s * r, center = pt(ax, ay), style = if (fill) androidx.compose.ui.graphics.drawscope.Fill else style)
        }
        when (kind) {
            Glyph.Orb -> {
                ring(0.5f, 0.5f, 0.24f)
                ring(0.47f, 0.47f, 0.08f, true)
            }
            Glyph.Library -> {
                line(0.30f, 0.22f, 0.30f, 0.78f, s * 0.13f)
                line(0.50f, 0.22f, 0.50f, 0.78f, s * 0.13f)
                line(0.70f, 0.26f, 0.76f, 0.78f, s * 0.13f)
            }
            Glyph.Tools -> {
                line(0.24f, 0.78f, 0.66f, 0.36f)
                line(0.72f, 0.20f, 0.72f, 0.34f, sw * 0.8f)
                line(0.65f, 0.27f, 0.79f, 0.27f, sw * 0.8f)
                line(0.30f, 0.28f, 0.30f, 0.38f, sw * 0.65f)
                line(0.25f, 0.33f, 0.35f, 0.33f, sw * 0.65f)
            }
            Glyph.More -> {
                ring(0.30f, 0.30f, 0.07f, true)
                ring(0.70f, 0.30f, 0.07f, true)
                ring(0.30f, 0.70f, 0.07f, true)
                ring(0.70f, 0.70f, 0.07f, true)
            }
            Glyph.Mic -> {
                drawRoundRect(
                    tint, topLeft = pt(0.38f, 0.12f), size = Size(s * 0.24f, s * 0.42f),
                    cornerRadius = CornerRadius(s * 0.12f), style = style
                )
                drawArc(tint, 0f, 180f, false, topLeft = pt(0.27f, 0.34f), size = Size(s * 0.46f, s * 0.44f), style = style)
                line(0.50f, 0.68f, 0.50f, 0.86f)
                line(0.36f, 0.88f, 0.64f, 0.88f)
            }
            Glyph.Send -> {
                line(0.22f, 0.78f, 0.78f, 0.22f)
                line(0.78f, 0.22f, 0.50f, 0.22f)
                line(0.78f, 0.22f, 0.78f, 0.50f)
            }
            Glyph.Stop -> drawRoundRect(
                tint, topLeft = pt(0.29f, 0.29f), size = Size(s * 0.42f, s * 0.42f),
                cornerRadius = CornerRadius(s * 0.09f), style = androidx.compose.ui.graphics.drawscope.Fill
            )
            Glyph.Close -> {
                line(0.28f, 0.28f, 0.72f, 0.72f)
                line(0.72f, 0.28f, 0.28f, 0.72f)
            }
            Glyph.Back -> {
                line(0.62f, 0.22f, 0.36f, 0.50f)
                line(0.36f, 0.50f, 0.62f, 0.78f)
            }
            Glyph.Chevron -> {
                line(0.38f, 0.22f, 0.64f, 0.50f)
                line(0.64f, 0.50f, 0.38f, 0.78f)
            }
            Glyph.Wave -> {
                val heights = floatArrayOf(0.18f, 0.34f, 0.46f, 0.30f, 0.16f)
                for (i in heights.indices) {
                    val px = 0.20f + i * 0.15f
                    line(px, 0.50f - heights[i], px, 0.50f + heights[i])
                }
            }
            Glyph.Keyboard -> {
                drawRoundRect(
                    tint, topLeft = pt(0.12f, 0.28f), size = Size(s * 0.76f, s * 0.44f),
                    cornerRadius = CornerRadius(s * 0.11f), style = style
                )
                ring(0.27f, 0.46f, 0.035f, true)
                ring(0.43f, 0.46f, 0.035f, true)
                ring(0.59f, 0.46f, 0.035f, true)
                ring(0.73f, 0.46f, 0.035f, true)
                line(0.32f, 0.61f, 0.68f, 0.61f, sw * 0.75f)
            }
            Glyph.Link -> {
                ring(0.38f, 0.5f, 0.20f)
                ring(0.62f, 0.5f, 0.20f)
            }
            Glyph.Draft -> {
                line(0.24f, 0.76f, 0.72f, 0.28f)
                line(0.24f, 0.76f, 0.20f, 0.82f)
                line(0.62f, 0.26f, 0.74f, 0.38f)
                line(0.34f, 0.66f, 0.44f, 0.76f)
            }
            Glyph.Inbox -> {
                drawArc(tint, 180f, 180f, false, topLeft = pt(0.24f, 0.16f), size = Size(s * 0.52f, s * 0.56f), style = style)
                line(0.22f, 0.68f, 0.78f, 0.68f)
                ring(0.5f, 0.82f, 0.05f, true)
            }
            Glyph.File -> {
                val p = Path().apply {
                    moveTo(x(0.27f), y(0.14f))
                    lineTo(x(0.62f), y(0.14f))
                    lineTo(x(0.75f), y(0.27f))
                    lineTo(x(0.75f), y(0.86f))
                    lineTo(x(0.27f), y(0.86f))
                    close()
                }
                drawPath(p, tint, style = style)
                line(0.62f, 0.14f, 0.62f, 0.27f, sw * 0.8f)
                line(0.62f, 0.27f, 0.75f, 0.27f, sw * 0.8f)
                line(0.38f, 0.48f, 0.64f, 0.48f, sw * 0.75f)
                line(0.38f, 0.62f, 0.64f, 0.62f, sw * 0.75f)
                line(0.38f, 0.76f, 0.54f, 0.76f, sw * 0.75f)
            }
            Glyph.Device -> {
                drawRoundRect(
                    tint, topLeft = pt(0.30f, 0.10f), size = Size(s * 0.40f, s * 0.80f),
                    cornerRadius = CornerRadius(s * 0.09f), style = style
                )
                ring(0.5f, 0.78f, 0.035f, true)
                line(0.44f, 0.22f, 0.56f, 0.22f, sw * 0.7f)
            }
            Glyph.Bolt -> {
                val p = Path().apply {
                    moveTo(x(0.58f), y(0.10f))
                    lineTo(x(0.27f), y(0.54f))
                    lineTo(x(0.48f), y(0.54f))
                    lineTo(x(0.41f), y(0.90f))
                    lineTo(x(0.74f), y(0.44f))
                    lineTo(x(0.53f), y(0.44f))
                    close()
                }
                drawPath(p, tint, style = androidx.compose.ui.graphics.drawscope.Fill)
            }
            Glyph.Core -> {
                drawRoundRect(
                    tint, topLeft = pt(0.26f, 0.26f), size = Size(s * 0.48f, s * 0.48f),
                    cornerRadius = CornerRadius(s * 0.09f), style = style
                )
                ring(0.5f, 0.5f, 0.09f)
                line(0.36f, 0.26f, 0.36f, 0.14f, sw * 0.7f)
                line(0.64f, 0.26f, 0.64f, 0.14f, sw * 0.7f)
                line(0.36f, 0.74f, 0.36f, 0.86f, sw * 0.7f)
                line(0.64f, 0.74f, 0.64f, 0.86f, sw * 0.7f)
                line(0.26f, 0.36f, 0.14f, 0.36f, sw * 0.7f)
                line(0.26f, 0.64f, 0.14f, 0.64f, sw * 0.7f)
                line(0.74f, 0.36f, 0.86f, 0.36f, sw * 0.7f)
                line(0.74f, 0.64f, 0.86f, 0.64f, sw * 0.7f)
            }
            Glyph.Lock -> {
                drawRoundRect(
                    tint, topLeft = pt(0.24f, 0.44f), size = Size(s * 0.52f, s * 0.40f),
                    cornerRadius = CornerRadius(s * 0.09f), style = style
                )
                drawArc(tint, 180f, 180f, false, topLeft = pt(0.34f, 0.14f), size = Size(s * 0.32f, s * 0.50f), style = style)
                ring(0.5f, 0.64f, 0.045f, true)
            }
            Glyph.Check -> {
                line(0.24f, 0.54f, 0.43f, 0.72f)
                line(0.43f, 0.72f, 0.78f, 0.30f)
            }
            Glyph.Download -> {
                line(0.5f, 0.14f, 0.5f, 0.64f)
                line(0.33f, 0.48f, 0.5f, 0.64f)
                line(0.5f, 0.64f, 0.67f, 0.48f)
                line(0.2f, 0.76f, 0.2f, 0.86f)
                line(0.2f, 0.86f, 0.8f, 0.86f)
                line(0.8f, 0.86f, 0.8f, 0.76f)
            }
        }
    }
}
