package io.github.veiledecho.airtele

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.UUID

class MainActivity : ComponentActivity() {
    private var listening by mutableStateOf(false)
    private var pairingPin by mutableStateOf("")
    private var shareStatus by mutableStateOf("")
    private var pendingImagePath: String? = null
    private val permissions = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        if (results[Manifest.permission.CAMERA] == true) startListening()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val preferences = getSharedPreferences("airtele", MODE_PRIVATE)
        pairingPin = preferences.getString("pin", "") ?: ""
        listening = GestureService.isRunning
        setContent {
            MaterialTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(
                        Modifier.padding(24.dp),
                        verticalArrangement = Arrangement.spacedBy(16.dp),
                    ) {
                        Text("AirTele", style = MaterialTheme.typography.headlineLarge)
                        Text("Share an image to AirTele or copy content, then use palm → fist to stage it. Fist → palm receives from a paired peer.")
                        OutlinedTextField(
                            value = pairingPin,
                            onValueChange = {
                                pairingPin = it
                                preferences.edit().putString("pin", it).apply()
                            },
                            label = { Text("Shared pairing PIN (6+ characters)") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Button(onClick = {
                                if (listening) stopListening() else askToStart()
                            }) {
                                Text(if (listening) "Stop listening" else "Start listening")
                            }
                        }
                        Text(
                            if (listening) "Camera and LAN listener active"
                            else "Listener stopped"
                        )
                        if (shareStatus.isNotBlank()) Text(shareStatus)
                        Text("Add the AirTele tile in Quick Settings for one-tap control.")
                    }
                }
            }
        }
        handleIncomingShare(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingShare(intent)
    }

    private fun handleIncomingShare(intent: Intent?) {
        if (intent == null || intent.action != Intent.ACTION_SEND ||
            intent.type?.startsWith("image/") != true
        ) return
        val uri = sharedUri(intent)
        if (uri == null) {
            shareStatus = "The shared image did not include a readable file."
            return
        }
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val imageFile = copyImageToCache(uri, intent.type)
                withContext(Dispatchers.Main) {
                    if (GestureService.isRunning) {
                        stageImageOnService(imageFile)
                        shareStatus = "Staged ${imageFile.name}; ready to drop."
                    } else {
                        pendingImagePath = imageFile.absolutePath
                        shareStatus = "${imageFile.name} is ready. Start listening to stage it."
                    }
                }
            } catch (error: Exception) {
                withContext(Dispatchers.Main) {
                    shareStatus = "Could not import image: ${error.message}"
                }
            }
        }
    }

    private fun sharedUri(intent: Intent): Uri? {
        intent.clipData?.let { clip ->
            if (clip.itemCount > 0) clip.getItemAt(0).uri?.let { return it }
        }
        @Suppress("DEPRECATION")
        return if (Build.VERSION.SDK_INT >= 33) {
            intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        } else {
            intent.getParcelableExtra(Intent.EXTRA_STREAM)
        }
    }

    private fun copyImageToCache(uri: Uri, sharedMime: String?): File {
        val resolver = contentResolver
        val mime = resolver.getType(uri) ?: sharedMime.orEmpty()
        require(mime.startsWith("image/")) { "The shared item is not an image" }
        val displayName = resolver.query(
            uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null
        )?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getString(0) else null
        } ?: "image"
        val basename = File(displayName).name
            .replace(Regex("[^A-Za-z0-9._ -]"), "_")
            .take(100)
            .ifBlank { "image" }
        val extension = MimeTypeMap.getSingleton().getExtensionFromMimeType(mime)
        val namedFile = if (!basename.contains('.') && extension != null) {
            "$basename.$extension"
        } else {
            basename
        }
        val destination = File(cacheDir, "staged-images").apply { mkdirs() }
        val target = File(destination, "${UUID.randomUUID()}-$namedFile")
        val input = resolver.openInputStream(uri) ?: error("Image content is not readable")
        input.use { source -> target.outputStream().use { output -> source.copyTo(output) } }
        return target
    }

    private fun stageImageOnService(file: File) {
        startService(
            Intent(this, GestureService::class.java)
                .setAction(GestureService.ACTION_STAGE_FILE)
                .putExtra(GestureService.EXTRA_STAGE_PATH, file.absolutePath)
        )
    }

    private fun askToStart() {
        if (pairingPin.length < 6) return
        val needed = buildList {
            add(Manifest.permission.CAMERA)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
        }.filter {
            ContextCompat.checkSelfPermission(this@MainActivity, it) !=
                PackageManager.PERMISSION_GRANTED
        }
        if (needed.isEmpty()) startListening() else permissions.launch(needed.toTypedArray())
    }

    private fun startListening() {
        if (pairingPin.length < 6) return
        val intent = Intent(this, GestureService::class.java)
            .setAction(GestureService.ACTION_START)
            .putExtra(GestureService.EXTRA_PIN, pairingPin)
        pendingImagePath?.let { intent.putExtra(GestureService.EXTRA_STAGE_PATH, it) }
        ContextCompat.startForegroundService(this, intent)
        listening = true
        pendingImagePath = null
    }

    private fun stopListening() {
        stopService(Intent(this, GestureService::class.java))
        listening = false
    }
}
