package io.github.veiledecho.airtele

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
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

class MainActivity : ComponentActivity() {
    private var listening by mutableStateOf(false)
    private var pairingPin by mutableStateOf("")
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
                        Text("Palm → fist stages clipboard text. Fist → palm receives from a paired peer.")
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
                        Text("Add the AirTele tile in Quick Settings for one-tap control.")
                    }
                }
            }
        }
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
        ContextCompat.startForegroundService(this, intent)
        listening = true
    }

    private fun stopListening() {
        stopService(Intent(this, GestureService::class.java))
        listening = false
    }
}
