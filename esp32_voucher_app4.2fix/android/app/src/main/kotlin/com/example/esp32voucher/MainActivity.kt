package com.example.esp32voucher

import android.Manifest
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothSocket
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.ActivityCompat
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import java.io.IOException
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

class MainActivity : FlutterActivity() {
    private val methodName = "com.example.esp32voucher/bluetooth"
    private val eventName = "com.example.esp32voucher/bluetooth_events"
    private val sppUuid: UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private var socket: BluetoothSocket? = null
    private var sink: EventChannel.EventSink? = null
    @Volatile private var reading = false
    private val readerGeneration = AtomicInteger(0)

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        EventChannel(flutterEngine.dartExecutor.binaryMessenger, eventName).setStreamHandler(
            object : EventChannel.StreamHandler {
                override fun onListen(arguments: Any?, events: EventChannel.EventSink?) { sink = events }
                override fun onCancel(arguments: Any?) { sink = null }
            })
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, methodName).setMethodCallHandler { call, result ->
            when (call.method) {
                "getBondedDevices" -> {
                    if (!hasConnectPermission()) { requestConnectPermission(); result.error("PERMISSION", "Bluetooth permission required", null); return@setMethodCallHandler }
                    try {
                        val adapter = bluetoothAdapter()
                        val list = adapter?.bondedDevices.orEmpty().map { mapOf("name" to it.name, "address" to it.address) }
                        result.success(list)
                    } catch (e: SecurityException) { result.error("PERMISSION", e.message, null) }
                }
                "connect" -> {
                    val address = call.argument<String>("address")
                    if (address == null) { result.error("ARGUMENT", "Missing device address", null); return@setMethodCallHandler }
                    if (!hasConnectPermission()) { requestConnectPermission(); result.error("PERMISSION", "Grant Nearby devices permission then retry", null); return@setMethodCallHandler }
                    executor.execute {
                        try {
                            closeSocket()
                            val device = bluetoothAdapter()?.getRemoteDevice(address) ?: throw IOException("Bluetooth unavailable")
                            val newSocket = device.createRfcommSocketToServiceRecord(sppUuid)
                            newSocket.connect()
                            socket = newSocket
                            emit(mapOf("type" to "connected", "name" to device.name, "address" to address))
                            resultOnMain(result, null)
                            val gen = readerGeneration.incrementAndGet()
                            Thread({ readLoop(newSocket, gen) }, "esp32-spp-reader").start()
                        } catch (e: Exception) {
                            closeSocket()
                            emit(mapOf("type" to "error", "message" to (e.message ?: "Connection failed")))
                            resultOnMain(result, e)
                        }
                    }
                }
                "send" -> {
                    val data = call.argument<Map<String, Any>>("data")
                    val active = socket
                    if (active == null || !active.isConnected) { result.error("NOT_CONNECTED", "Connect to ESP32 first", null); return@setMethodCallHandler }
                    executor.execute {
                        try {
                            val line = JSONObject(data ?: emptyMap<String, Any>()).toString() + "\n"
                            active.outputStream.write(line.toByteArray(Charsets.UTF_8)); active.outputStream.flush()
                            resultOnMain(result, null)
                        } catch (e: Exception) { resultOnMain(result, e) }
                    }
                }
                "disconnect" -> { executor.execute { closeSocket(emitDisconnected = true) }; result.success(null) }
                else -> result.notImplemented()
            }
        }
    }

    private fun bluetoothAdapter(): BluetoothAdapter? =
        (getSystemService(BLUETOOTH_SERVICE) as BluetoothManager).adapter

    private fun hasConnectPermission(): Boolean = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
        ActivityCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED

    private fun requestConnectPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.BLUETOOTH_CONNECT), 410)
        }
    }

    private fun readLoop(active: BluetoothSocket, gen: Int) {
        reading = true
        val input = active.inputStream
        val buffer = ByteArray(1024)
        val pending = StringBuilder()
        try {
            while (reading && active.isConnected) {
                val count = input.read(buffer)
                if (count < 0) break
                pending.append(String(buffer, 0, count, Charsets.UTF_8))
                while (true) {
                    val newline = pending.indexOf("\n")
                    if (newline < 0) break
                    val line = pending.substring(0, newline).trim()
                    pending.delete(0, newline + 1)
                    if (line.isNotEmpty()) emit(mapOf("type" to "data", "data" to line))
                }
            }
        } catch (_: IOException) {
            // The disconnect event below is the UI-visible signal.
        } finally {
            reading = false
            val shouldEmit = synchronized(this) {
                if (socket === active) {
                    socket = null
                    true
                } else {
                    false
                }
            }
            try { active.close() } catch (_: IOException) {}
            if (shouldEmit && gen == readerGeneration.get()) {
                emit(mapOf("type" to "disconnected"))
            }
        }
    }

    private fun emit(value: Map<String, Any?>) { mainHandler.post { sink?.success(value) } }
    private fun resultOnMain(result: MethodChannel.Result, error: Exception?) = mainHandler.post {
        if (error == null) result.success(null) else result.error("BLUETOOTH", error.message, null)
    }
    private fun closeSocket(emitDisconnected: Boolean = false) {
        readerGeneration.incrementAndGet()
        reading = false
        val current = synchronized(this) {
            val s = socket
            socket = null
            s
        }
        try { current?.close() } catch (_: Exception) {}
        if (current != null && emitDisconnected) {
            emit(mapOf("type" to "disconnected"))
        }
    }

    override fun onDestroy() { closeSocket(false); mainHandler.removeCallbacksAndMessages(null); executor.shutdownNow(); super.onDestroy() }
}
