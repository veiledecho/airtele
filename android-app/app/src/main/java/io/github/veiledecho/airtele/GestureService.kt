package io.github.veiledecho.airtele

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.provider.MediaStore
import android.util.Log
import android.webkit.MimeTypeMap
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import com.google.mediapipe.framework.image.BitmapImageBuilder
import com.google.mediapipe.tasks.core.BaseOptions
import com.google.mediapipe.tasks.vision.core.RunningMode
import com.google.mediapipe.tasks.vision.handlandmarker.HandLandmarker
import java.io.File
import java.net.URL
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import kotlin.math.sqrt

class GestureService : LifecycleService() {
    companion object {
        const val ACTION_START = "io.github.veiledecho.airtele.START"
        const val ACTION_STAGE_FILE = "io.github.veiledecho.airtele.STAGE_FILE"
        const val EXTRA_PIN = "pairing_pin"
        const val EXTRA_STAGE_PATH = "staged_file_path"
        private const val CHANNEL_ID = "airtele_listener"
        private const val NOTIFICATION_ID = 1431
        @Volatile var isRunning: Boolean = false
            private set
    }

    private lateinit var analyzerExecutor: ExecutorService
    private var landmarker: HandLandmarker? = null
    private var lanClient: LanClient? = null
    private var armedAt = 0L
    private var palmSince = 0L
    private var lastGesture = "OTHER"
    private var candidateGesture = "OTHER"
    private var candidateSince = 0L
    private var holding = false
    private var transferInProgress = false
    @Volatile private var explicitStagedFile: File? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        if (intent?.action == ACTION_STAGE_FILE && isRunning) {
            val path = intent.getStringExtra(EXTRA_STAGE_PATH)
            if (path != null) {
                val file = File(path)
                runCatching { lanClient?.stage(file) }
                    .onSuccess {
                        explicitStagedFile = file
                        setStatus("Staged ${file.name} — ready to drop")
                    }
                    .onFailure { setStatus("Could not stage image: ${it.message}") }
            }
        } else if (intent?.action == ACTION_START && !isRunning) {
            val pin = intent.getStringExtra(EXTRA_PIN).orEmpty()
            if (pin.length < 6 || ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA)
                != PackageManager.PERMISSION_GRANTED
            ) {
                stopSelf()
                return START_NOT_STICKY
            }
            startForeground(NOTIFICATION_ID, notification("Listening for hand gestures"))
            isRunning = true
            analyzerExecutor = Executors.newSingleThreadExecutor()
            lanClient = LanClient(this, pin, ::setStatus)
            intent.getStringExtra(EXTRA_STAGE_PATH)?.let { path ->
                val file = File(path)
                runCatching { lanClient?.stage(file) }
                    .onSuccess { explicitStagedFile = file }
                    .onFailure { setStatus("Could not stage shared file: ${it.message}") }
            }
            Thread({ runCatching { lanClient?.startServer() }.onFailure { setStatus("LAN server: ${it.message}") } }, "airtele-lan").start()
            startCamera()
        }
        return START_STICKY
    }

    private fun startCamera() {
        val model = File(filesDir, "hand_landmarker.task")
        analyzerExecutor.execute {
            try {
                if (!model.exists()) {
                    URL("https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task")
                        .openStream().use { input -> model.outputStream().use(input::copyTo) }
                }
                val base = BaseOptions.builder().setModelAssetPath(model.absolutePath).build()
                landmarker = HandLandmarker.createFromOptions(
                    this,
                    HandLandmarker.HandLandmarkerOptions.builder()
                        .setBaseOptions(base)
                        .setRunningMode(RunningMode.VIDEO)
                        .setNumHands(1)
                        .setMinHandDetectionConfidence(0.65f)
                        .setMinTrackingConfidence(0.55f)
                        .build()
                )
                val provider = ProcessCameraProvider.getInstance(this).get()
                val analysis = ImageAnalysis.Builder()
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .build()
                analysis.setAnalyzer(analyzerExecutor, ::analyze)
                provider.unbindAll()
                provider.bindToLifecycle(
                    this,
                    CameraSelector.DEFAULT_FRONT_CAMERA,
                    analysis,
                )
            } catch (error: Exception) {
                Log.e("AirTele", "Camera initialization failed", error)
                setStatus("Camera unavailable: ${error.message}")
                stopSelf()
            }
        }
    }

    private fun analyze(proxy: ImageProxy) {
        try {
            val bitmap = proxy.toBitmap()
            val rotated = if (proxy.imageInfo.rotationDegrees == 0) bitmap else {
                val matrix = android.graphics.Matrix().apply {
                    postRotate(proxy.imageInfo.rotationDegrees.toFloat())
                }
                Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, matrix, true)
            }
            val image = BitmapImageBuilder(rotated).build()
            val result = landmarker?.detectForVideo(image, SystemClock.uptimeMillis())
            val landmarks = result?.landmarks()?.firstOrNull()
            val gesture = when {
                landmarks == null -> "OTHER"
                isOpenPalm(landmarks) -> "OPEN_PALM"
                isFist(landmarks) -> "FIST"
                else -> "OTHER"
            }
            handleGesture(gesture, SystemClock.elapsedRealtime())
            if (rotated !== bitmap) rotated.recycle()
            bitmap.recycle()
        } catch (error: Exception) {
            Log.w("AirTele", "Frame analysis failed", error)
        } finally {
            proxy.close()
        }
    }

    private fun handleGesture(gesture: String, now: Long) {
        if (gesture != candidateGesture) {
            candidateGesture = gesture
            candidateSince = now
            return
        }
        if (now - candidateSince < 80) return
        val dropped = gesture == "OPEN_PALM" && lastGesture == "FIST"
        if (gesture != lastGesture) lastGesture = gesture

        if (gesture == "OPEN_PALM") {
            if (palmSince == 0L) palmSince = now
            if (!holding && armedAt == 0L && now - palmSince >= 300) armedAt = now
        } else {
            palmSince = 0
        }
        if (gesture == "FIST" && armedAt > 0 && now - armedAt <= 1500 && !holding) {
            holding = true
            armedAt = 0
            stageClipboard()
        } else if (armedAt > 0 && now - armedAt > 1500) {
            armedAt = 0
        }
        if (dropped && !transferInProgress) {
            transferInProgress = true
            Thread({
                try {
                    val peer = lanClient?.discoverPeers()?.firstOrNull { it.staged }
                    if (peer == null) {
                        setStatus("No staged peer found")
                    } else {
                        val file = lanClient?.requestDrop(peer)
                        if (file != null) saveToDownloads(file)
                    }
                } catch (error: Exception) {
                    setStatus("Transfer failed: ${error.message}")
                } finally {
                    holding = false
                    transferInProgress = false
                    setStatus("Listening for hand gestures")
                }
            }, "airtele-drop").start()
        }
    }

    private fun stageClipboard() {
        Thread({
            try {
                explicitStagedFile?.takeIf { it.isFile }?.let { shared ->
                    lanClient?.stage(shared)
                    setStatus("Staged ${shared.name} — ready to drop")
                    return@Thread
                }
                val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                val item = clipboard.primaryClip?.getItemAt(0)
                val uri = item?.uri
                if (uri != null && isImageUri(uri)) {
                    val image = copyUriToCache(uri)
                    lanClient?.stage(image)
                    setStatus("Grabbed ${image.name} — ready to drop")
                    return@Thread
                }
                val text = item?.coerceToText(this)?.toString()
                if (text.isNullOrBlank()) {
                    setStatus("Grab detected; share an image or copy text to stage it")
                    return@Thread
                }
                val file = File(cacheDir, "clipboard.txt").apply { writeText(text) }
                lanClient?.stage(file)
                setStatus("Grabbed clipboard text — ready to drop")
            } catch (error: Exception) {
                setStatus("Could not stage clipboard: ${error.message}")
            }
        }, "airtele-stage").start()
    }

    private fun isImageUri(uri: android.net.Uri): Boolean {
        val mime = contentResolver.getType(uri)
        if (mime?.startsWith("image/") == true) return true
        val extension = uri.lastPathSegment?.substringAfterLast('.', "")?.lowercase().orEmpty()
        return MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension)
            ?.startsWith("image/") == true
    }

    private fun copyUriToCache(uri: android.net.Uri): File {
        val mime = contentResolver.getType(uri).orEmpty()
        val displayName = contentResolver.query(
            uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null
        )?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getString(0) else null
        } ?: "clipboard-image"
        val safeName = File(displayName).name
            .replace(Regex("[^A-Za-z0-9._ -]"), "_")
            .take(100)
            .ifBlank { "clipboard-image" }
        val extension = MimeTypeMap.getSingleton().getExtensionFromMimeType(mime)
        val namedFile = if (!safeName.contains('.') && extension != null) {
            "$safeName.$extension"
        } else {
            safeName
        }
        val directory = File(cacheDir, "staged-images").apply { mkdirs() }
        val target = File(directory, "${System.currentTimeMillis()}-$namedFile")
        val input = contentResolver.openInputStream(uri) ?: error("Image URI is not readable")
        input.use { source -> target.outputStream().use(source::copyTo) }
        require(
            target.isFile && target.length() > 0L &&
                (mime.startsWith("image/") ||
                    MimeTypeMap.getSingleton().getMimeTypeFromExtension(
                        target.extension.lowercase()
                    )?.startsWith("image/") == true)
        ) {
            "Image content is empty or invalid"
        }
        return target
    }

    private fun saveToDownloads(file: File) {
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, file.name)
            put(
                MediaStore.Downloads.MIME_TYPE,
                java.net.URLConnection.guessContentTypeFromName(file.name)
                    ?: "application/octet-stream",
            )
            put(MediaStore.Downloads.RELATIVE_PATH, "Download/AirTele")
        }
        val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: error("Downloads provider did not create a destination")
        contentResolver.openOutputStream(uri)?.use { output ->
            file.inputStream().use { input -> input.copyTo(output) }
        } ?: error("Downloads destination could not be opened")
        setStatus("Saved ${file.name} to Downloads/AirTele")
        val notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle("AirTele transfer complete")
            .setContentText(file.name)
            .setAutoCancel(true)
            .build()
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID + 1, notification)
    }

    private fun setStatus(message: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(NOTIFICATION_ID, notification(message))
    }

    private fun notification(message: String): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "AirTele listener", NotificationManager.IMPORTANCE_LOW)
            )
        }
        val launch = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("AirTele")
            .setContentText(message)
            .setContentIntent(launch)
            .setOngoing(true)
            .build()
    }

    private fun isOpenPalm(points: List<com.google.mediapipe.tasks.components.containers.NormalizedLandmark>): Boolean {
        if (points.size < 21) return false
        val wrist = points[0]
        val pairs = listOf(8 to 6, 12 to 10, 16 to 14, 20 to 18)
        val extended = pairs.count { (tip, pip) ->
            distance(points[tip], wrist) > distance(points[pip], wrist) * 1.12
        }
        return extended >= 3 && distance(points[4], points[5]) > distance(points[3], points[5]) * 1.05
    }

    private fun isFist(points: List<com.google.mediapipe.tasks.components.containers.NormalizedLandmark>): Boolean {
        if (points.size < 21) return false
        val palm = points[9]
        val pairs = listOf(8 to 6, 12 to 10, 16 to 14, 20 to 18)
        val folded = pairs.count { (tip, pip) ->
            distance(points[tip], palm) < distance(points[pip], palm) * 1.08
        }
        return folded >= 3 && distance(points[4], palm) < distance(points[3], palm) * 1.35
    }

    private fun distance(
        a: com.google.mediapipe.tasks.components.containers.NormalizedLandmark,
        b: com.google.mediapipe.tasks.components.containers.NormalizedLandmark,
    ): Double {
        val dx = (a.x() - b.x()).toDouble()
        val dy = (a.y() - b.y()).toDouble()
        return sqrt(dx * dx + dy * dy)
    }

    override fun onDestroy() {
        isRunning = false
        runCatching { landmarker?.close() }
        if (::analyzerExecutor.isInitialized) analyzerExecutor.shutdownNow()
        lanClient?.close()
        super.onDestroy()
    }

    override fun onBind(intent: Intent): IBinder? = super.onBind(intent)
}
