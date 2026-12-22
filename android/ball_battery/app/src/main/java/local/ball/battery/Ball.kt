package local.ball.battery

import android.Manifest
import android.app.PendingIntent
import android.bluetooth.BluetoothManager
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.bluetooth.le.BluetoothLeScanner
import java.io.File

/** One battery reading as the ball broadcast it, with the time the phone received it. */
data class Reading(val at: Long, val mv: Int, val percent: Int, val flags: Int, val seq: Int) {
    val plausible get() = flags and 1 != 0
    val atRest get() = flags and 2 != 0       // taken on a timer wake, with nothing else running
    val usb get() = flags and 4 != 0
}

/**
 * The ball's broadcast: a non-connectable Bluetooth LE advertisement without a name,
 * manufacturer data with company id 0xFFFF and the payload
 * 'B' 'B' version flags mV(lo hi) percent seq(lo hi)   (firmware/ball/ball.ino).
 */
object Ball {
    const val COMPANY = 0xFFFF
    private val PREFIX = byteArrayOf('B'.code.toByte(), 'B'.code.toByte(), 1)

    fun filters(): List<ScanFilter> = listOf(
        ScanFilter.Builder()
            .setManufacturerData(COMPANY, PREFIX, byteArrayOf(-1, -1, -1))
            .build()
    )

    fun parse(r: ScanResult): Reading? {
        val d = r.scanRecord?.getManufacturerSpecificData(COMPANY) ?: return null
        if (d.size < 9 || d[0] != PREFIX[0] || d[1] != PREFIX[1] || d[2] != PREFIX[2]) return null
        fun u8(i: Int) = d[i].toInt() and 0xFF
        return Reading(
            at = System.currentTimeMillis(),
            mv = u8(4) or (u8(5) shl 8),
            percent = u8(6),
            flags = u8(3),
            seq = u8(7) or (u8(8) shl 8),
        )
    }

    fun canScan(ctx: Context) =
        ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED

    fun scanner(ctx: Context): BluetoothLeScanner? =
        ctx.getSystemService(BluetoothManager::class.java)?.adapter?.takeIf { it.isEnabled }?.bluetoothLeScanner

    private fun backgroundIntent(ctx: Context) = PendingIntent.getBroadcast(
        ctx, 0, Intent(ctx, ScanReceiver::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
    )

    /**
     * Hands a filtered scan to Android: the Bluetooth chip watches for the ball's packets,
     * also with the screen off and the app closed, and wakes [ScanReceiver] for each.
     * Returns false if Bluetooth is off or the permission is missing.
     */
    fun startBackground(ctx: Context): Boolean {
        if (!canScan(ctx)) return false
        val sc = scanner(ctx) ?: return false
        return try {
            val pi = backgroundIntent(ctx)
            sc.stopScan(pi)
            val settings = ScanSettings.Builder()
                .setScanMode(ScanSettings.SCAN_MODE_LOW_POWER)
                .setCallbackType(ScanSettings.CALLBACK_TYPE_ALL_MATCHES)
                .build()
            sc.startScan(filters(), settings, pi) == 0
        } catch (e: SecurityException) {
            false
        }
    }
}

/** Receives the background scan's results. */
class ScanReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val results = intent.getParcelableArrayListExtra(
            BluetoothLeScanner.EXTRA_LIST_SCAN_RESULT, ScanResult::class.java
        ) ?: return
        val store = Store(ctx)
        for (r in results) Ball.parse(r)?.let { store.add(it, background = true) }
    }
}

/** Registers the background scan again after the phone has restarted. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED) Ball.startBackground(ctx)
    }
}

/**
 * The readings received, one line each in a file: time, mV, percent, flags, seq.
 * A broadcast repeats the same reading for a while; a reading is kept once (by seq).
 * Readings older than 7 days are dropped.
 */
class Store(ctx: Context) {
    private val file = File(ctx.filesDir, "readings.csv")
    private val meta = ctx.getSharedPreferences("store", Context.MODE_PRIVATE)

    fun all(): List<Reading> = synchronized(LOCK) {
        if (!file.exists()) return emptyList()
        file.readLines().mapNotNull { line ->
            val p = line.split(',')
            if (p.size != 5) null
            else runCatching { Reading(p[0].toLong(), p[1].toInt(), p[2].toInt(), p[3].toInt(), p[4].toInt()) }.getOrNull()
        }
    }

    fun add(r: Reading, background: Boolean) = synchronized(LOCK) {
        if (background) meta.edit().putLong("lastBackground", r.at).apply()
        val list = all()
        val recent = list.filter { r.at - it.at < 2 * 3600_000L }
        if (recent.any { it.seq == r.seq }) return
        val keep = (list + r).filter { r.at - it.at < 7 * 24 * 3600_000L }
        if (keep.size == list.size + 1) file.appendText(line(r))
        else file.writeText(keep.joinToString("") { line(it) })
    }

    fun lastBackground(): Long = meta.getLong("lastBackground", 0)

    private fun line(r: Reading) = "${r.at},${r.mv},${r.percent},${r.flags},${r.seq}\n"

    companion object { private val LOCK = Any() }
}
