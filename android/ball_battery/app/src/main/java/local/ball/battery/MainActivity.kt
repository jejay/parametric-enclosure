package local.ball.battery

import android.Manifest
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import java.text.DateFormat
import java.util.Date
import kotlin.math.abs

/**
 * Shows the ball's battery from its Bluetooth broadcast: the three newest readings and the
 * reading closest to an hour ago (at least half an hour old). While the app is open it
 * listens continuously; otherwise Android's background scan collects readings for it.
 */
class MainActivity : ComponentActivity() {
    private lateinit var store: Store
    private var version by mutableLongStateOf(0L)          // bumped when a reading arrives
    private var status by mutableStateOf("")
    private var foreground: ScanCallback? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        store = Store(this)
        setContent { BallTheme { Screen() } }
    }

    override fun onResume() { super.onResume(); startListening() }
    override fun onPause() { stopForeground(); super.onPause() }

    private fun startListening() {
        if (!Ball.canScan(this)) { status = "Needs the permission for nearby devices."; return }
        val sc = Ball.scanner(this)
        if (sc == null) { status = "Bluetooth is off."; return }
        val bg = Ball.startBackground(this)
        stopForeground()
        val cb = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                Ball.parse(result)?.let { store.add(it, background = false); version++ }
            }
            override fun onScanFailed(errorCode: Int) { status = "Listening failed (error $errorCode)." }
        }
        try {
            sc.startScan(
                Ball.filters(),
                ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(),
                cb,
            )
            foreground = cb
            status = "Listening" + if (bg) ", also in the background." else "; background listening could not be started."
        } catch (e: SecurityException) {
            status = "Needs the permission for nearby devices."
        }
    }

    private fun stopForeground() {
        val cb = foreground ?: return
        foreground = null
        try { Ball.scanner(this)?.stopScan(cb) } catch (_: SecurityException) {}
    }

    @Composable
    private fun Screen() {
        val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { startListening() }
        LaunchedEffect(Unit) { if (!Ball.canScan(this@MainActivity)) ask.launch(Manifest.permission.BLUETOOTH_SCAN) }
        var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
        LaunchedEffect(Unit) { while (true) { now = System.currentTimeMillis(); delay(1000) } }
        val readings = remember(version, now / 5000) { store.all().sortedByDescending { it.at } }
        val newest = readings.take(3)
        val hourAgo = readings
            .filter { now - it.at >= 30 * 60_000L }
            .minByOrNull { abs(now - it.at - 60 * 60_000L) }

        Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Column(
                modifier = Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp)
                    .verticalScroll(rememberScrollState()),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text("Battery", style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(16.dp))
                val top = newest.firstOrNull()
                Text(
                    text = if (top != null && top.plausible) "${top.percent} %" else "–",
                    fontSize = 64.sp, fontWeight = FontWeight.Bold,
                )
                LinearProgressIndicator(
                    progress = { if (top != null && top.plausible) top.percent / 100f else 0f },
                    modifier = Modifier.fillMaxWidth().height(10.dp),
                )
                Spacer(Modifier.height(8.dp))
                Text(if (top != null) "%.2f V · %s".format(top.mv / 1000f, age(now - top.at)) else "no reading yet",
                    fontSize = 22.sp)

                Spacer(Modifier.height(24.dp))
                Section("Newest readings")
                if (newest.isEmpty()) Text("None yet. The ball broadcasts every 20 s while it is awake, and every 30 min from its sleep.",
                    style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center)
                newest.forEach { ReadingRow(it, now) }

                Spacer(Modifier.height(20.dp))
                Section("About an hour ago")
                if (hourAgo != null) ReadingRow(hourAgo, now)
                else Text("No reading older than half an hour yet.", style = MaterialTheme.typography.bodyMedium)

                Spacer(Modifier.height(24.dp))
                Text(status, style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center)
                val lb = store.lastBackground()
                Text(if (lb > 0) "Last reading received in the background: ${clock(lb)}" else "No reading received in the background yet.",
                    style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center)
                Spacer(Modifier.height(12.dp))
                val ctx = LocalContext.current
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(onClick = { startListening() }) { Text("Listen again") }
                    Button(onClick = {
                        ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.fromParts("package", ctx.packageName, null)))
                    }) { Text("App settings") }
                }
                Spacer(Modifier.height(8.dp))
                Text("For background readings on Xiaomi: in App settings set Battery saver to \"No restrictions\" and switch Autostart on. " +
                    "Percent comes from the voltage: it reads high while charging and a little low under load; " +
                    "readings marked \"at rest\" were taken with nothing else running.",
                    style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center)
            }
        }
    }

    @Composable
    private fun Section(title: String) {
        Text(title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.fillMaxWidth())
        HorizontalDivider(Modifier.padding(vertical = 4.dp))
    }

    @Composable
    private fun ReadingRow(r: Reading, now: Long) {
        Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalArrangement = Arrangement.SpaceBetween) {
            Text("${clock(r.at)} · ${age(now - r.at)}", style = MaterialTheme.typography.bodyMedium)
            val tags = listOfNotNull(if (r.atRest) "at rest" else null, if (r.usb) "USB" else null)
            Text((if (r.plausible) "${r.percent} % · " else "? · ") + "%.2f V".format(r.mv / 1000f) +
                if (tags.isEmpty()) "" else "  (" + tags.joinToString(", ") + ")",
                style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
        }
    }

    private fun clock(t: Long) = DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(t))

    private fun age(ms: Long): String {
        val s = ms / 1000
        return when {
            s < 60 -> "${s}s ago"
            s < 3600 -> "${s / 60} min ago"
            else -> "${s / 3600} h ${s % 3600 / 60} min ago"
        }
    }
}

@Composable
fun BallTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val context = LocalContext.current
    val scheme = when {
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ->
            if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        dark -> darkColorScheme()
        else -> lightColorScheme()
    }
    MaterialTheme(colorScheme = scheme, content = content)
}
