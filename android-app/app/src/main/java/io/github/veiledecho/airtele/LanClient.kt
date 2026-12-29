package io.github.veiledecho.airtele

import android.content.Context
import android.net.wifi.WifiManager
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URL
import java.net.URLEncoder
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.UUID
import javax.crypto.Mac
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec
import kotlin.concurrent.thread

data class LanPeer(
    val deviceId: String,
    val name: String,
    val os: String,
    val host: String,
    val port: Int,
    val staged: Boolean,
)

class LanClient(
    private val context: Context,
    private val pin: String,
    private val status: (String) -> Unit,
) : AutoCloseable {
    private val deviceId = UUID.randomUUID().toString().replace("-", "").take(16)
    private val server = ServerSocket(0)
    @Volatile private var stagedFile: File? = null
    @Volatile private var running = true
    private val wifiLock = (context.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager)
        .createMulticastLock("airtele-discovery").apply { setReferenceCounted(false); acquire() }

    fun startServer() {
        thread(name = "airtele-http") {
            while (running) {
                try {
                    val socket = server.accept()
                    thread(name = "airtele-request") { handle(socket) }
                } catch (_: Exception) {
                    if (running) status("LAN listener stopped")
                }
            }
        }
        thread(name = "airtele-broadcast") {
            val socket = DatagramSocket().apply { broadcast = true }
            try {
                while (running) {
                    val packet = JSONObject()
                        .put("protocol", 1)
                        .put("device_id", deviceId)
                        .put("name", android.os.Build.MODEL.take(128))
                        .put("os", "Android")
                        .put("port", server.localPort)
                        .put("staged", stagedFile?.isFile == true)
                        .put("state", if (stagedFile?.isFile == true) "STAGED_READY" else "ONLINE")
                        .toString().toByteArray(StandardCharsets.UTF_8)
                    runCatching {
                        socket.send(DatagramPacket(packet, packet.size, InetAddress.getByName("255.255.255.255"), 54321))
                    }
                    Thread.sleep(2000)
                }
            } finally {
                socket.close()
            }
        }
    }

    fun stage(file: File) {
        require(file.isFile) { "Staged content must be a regular file" }
        stagedFile = file
    }

    fun discoverPeers(listenMillis: Int = 1500): List<LanPeer> {
        val peers = linkedMapOf<String, LanPeer>()
        DatagramSocket(54321).use { socket ->
            socket.soTimeout = 250
            val deadline = System.currentTimeMillis() + listenMillis
            while (System.currentTimeMillis() < deadline) {
                try {
                    val bytes = ByteArray(4096)
                    val packet = DatagramPacket(bytes, bytes.size)
                    socket.receive(packet)
                    val json = JSONObject(String(packet.data, 0, packet.length, StandardCharsets.UTF_8))
                    if (json.optInt("protocol") != 1) continue
                    val id = json.getString("device_id")
                    if (id == deviceId) continue
                    peers[id] = LanPeer(
                        id,
                        json.optString("name", "Unknown"),
                        json.optString("os", "unknown"),
                        packet.address.hostAddress ?: continue,
                        json.getInt("port"),
                        json.optBoolean("staged"),
                    )
                } catch (_: java.net.SocketTimeoutException) {
                    continue
                } catch (_: Exception) {
                    continue
                }
            }
        }
        return peers.values.toList()
    }

    fun requestDrop(peer: LanPeer): File {
        val base = "http://${peer.host}:${peer.port}"
        val challenge = JSONObject(httpText(URL("$base/challenge"))).getString("nonce")
        val key = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
            .generateSecret(PBEKeySpec(pin.toCharArray(), "airtele-pair-v1".toByteArray(), 180000, 256))
            .encoded
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        val proof = mac.doFinal(challenge.toByteArray())
            .joinToString("") { "%02x".format(it.toInt() and 0xff) }
        val pair = httpJson(URL("$base/pair"), JSONObject().put("nonce", challenge).put("proof", proof))
        val token = pair.getString("token")
        val connection = URL("$base/drop").openConnection() as HttpURLConnection
        connection.requestMethod = "POST"
        connection.connectTimeout = 10000
        connection.readTimeout = 180000
        connection.setRequestProperty("Authorization", "Bearer $token")
        if (connection.responseCode != 200) error("Peer refused transfer (${connection.responseCode})")
        val disposition = connection.getHeaderField("Content-Disposition").orEmpty()
        val rawName = Regex("filename\\*=UTF-8''([^;]+)").find(disposition)?.groupValues?.get(1)
            ?.let { java.net.URLDecoder.decode(it, "UTF-8") } ?: "AirTele-transfer"
        val safeName = File(rawName).name.ifBlank { "AirTele-transfer" }
        val output = File(context.cacheDir, safeName)
        connection.inputStream.use { input -> output.outputStream().use(input::copyTo) }
        connection.disconnect()
        return output
    }

    private fun httpText(url: URL): String {
        val connection = url.openConnection() as HttpURLConnection
        connection.connectTimeout = 10000
        connection.readTimeout = 10000
        return connection.inputStream.bufferedReader().use { it.readText() }.also { connection.disconnect() }
    }

    private fun httpJson(url: URL, body: JSONObject): JSONObject {
        val connection = url.openConnection() as HttpURLConnection
        connection.requestMethod = "POST"
        connection.doOutput = true
        connection.connectTimeout = 10000
        connection.readTimeout = 10000
        connection.setRequestProperty("Content-Type", "application/json")
        connection.outputStream.use { it.write(body.toString().toByteArray(StandardCharsets.UTF_8)) }
        val code = connection.responseCode
        val stream = if (code in 200..299) connection.inputStream else connection.errorStream
        val text = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
        connection.disconnect()
        if (code !in 200..299) error("Pairing failed ($code): $text")
        return JSONObject(text)
    }

    private fun handle(socket: Socket) {
        socket.use { client ->
            client.soTimeout = 10000
            val input = BufferedInputStream(client.getInputStream())
            val output = BufferedOutputStream(client.getOutputStream())
            val requestLine = readLine(input) ?: return
            val parts = requestLine.split(" ")
            if (parts.size < 2) return
            val headers = mutableMapOf<String, String>()
            while (true) {
                val line = readLine(input) ?: return
                if (line.isEmpty()) break
                val split = line.indexOf(':')
                if (split > 0) headers[line.substring(0, split).trim().lowercase()] =
                    line.substring(split + 1).trim()
            }
            when {
                parts[0] == "GET" && parts[1] == "/challenge" -> {
                    val nonce = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(24).also { java.security.SecureRandom().nextBytes(it) })
                    val now = System.currentTimeMillis()
                    challenges.entries.removeIf { it.value < now }
                    challenges[nonce] = now + 60000
                    sendJson(output, 200, JSONObject().put("nonce", nonce))
                }
                parts[0] == "POST" && parts[1] == "/pair" -> {
                    val body = readBody(input, headers["content-length"]?.toIntOrNull() ?: 0)
                    val request = JSONObject(String(body, StandardCharsets.UTF_8))
                    val nonce = request.optString("nonce")
                    val key = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
                        .generateSecret(PBEKeySpec(pin.toCharArray(), "airtele-pair-v1".toByteArray(), 180000, 256)).encoded
                    val mac = Mac.getInstance("HmacSHA256")
                    mac.init(SecretKeySpec(key, "HmacSHA256"))
                    val expected = mac.doFinal(nonce.toByteArray())
                        .joinToString("") { "%02x".format(it.toInt() and 0xff) }
                    val expires = challenges.remove(nonce)
                    if (expires == null || System.currentTimeMillis() > expires ||
                        !MessageDigest.isEqual(expected.toByteArray(), request.optString("proof").toByteArray())
                    ) {
                        sendJson(output, 401, JSONObject().put("error", "pairing rejected"))
                    } else {
                        val token = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32).also { java.security.SecureRandom().nextBytes(it) })
                        sessions[token] = System.currentTimeMillis() + 600000
                        sendJson(output, 200, JSONObject().put("token", token))
                    }
                }
                parts[0] == "POST" && parts[1] == "/drop" -> {
                    val token = headers["authorization"]?.removePrefix("Bearer ")
                    val expires = token?.let(sessions::remove)
                    val file = stagedFile
                    if (expires == null || System.currentTimeMillis() > expires) {
                        sendJson(output, 401, JSONObject().put("error", "authentication required"))
                    } else if (file == null || !file.isFile) {
                        sendJson(output, 404, JSONObject().put("error", "nothing is staged"))
                    } else {
                        val filename = URLEncoder.encode(file.name, "UTF-8").replace("+", "%20")
                        val contentType = java.net.URLConnection.guessContentTypeFromName(file.name)
                            ?: "application/octet-stream"
                        output.write(("HTTP/1.1 200 OK\r\nContent-Type: $contentType\r\nContent-Disposition: attachment; filename*=UTF-8''$filename\r\nContent-Length: ${file.length()}\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n").toByteArray())
                        file.inputStream().use { it.copyTo(output) }
                        output.flush()
                    }
                }
                else -> sendJson(output, 404, JSONObject().put("error", "not found"))
            }
        }
    }

    private val challenges = java.util.concurrent.ConcurrentHashMap<String, Long>()
    private val sessions = java.util.concurrent.ConcurrentHashMap<String, Long>()

    private fun sendJson(output: BufferedOutputStream, code: Int, json: JSONObject) {
        val body = json.toString().toByteArray(StandardCharsets.UTF_8)
        val reason = if (code == 200) "OK" else if (code == 401) "Unauthorized" else "Error"
        output.write("HTTP/1.1 $code $reason\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".toByteArray())
        output.write(body)
        output.flush()
    }

    private fun readLine(input: BufferedInputStream): String? {
        val bytes = ByteArrayOutputStream()
        while (bytes.size() < 8192) {
            val value = input.read()
            if (value < 0) return if (bytes.size() == 0) null else bytes.toString("UTF-8")
            if (value == 10) break
            if (value != 13) bytes.write(value)
        }
        return bytes.toString("UTF-8")
    }

    private fun readBody(input: BufferedInputStream, length: Int): ByteArray {
        require(length in 1..16384) { "Invalid request body size" }
        val body = ByteArray(length)
        var offset = 0
        while (offset < length) {
            val count = input.read(body, offset, length - offset)
            if (count < 0) error("Truncated request body")
            offset += count
        }
        return body
    }

    override fun close() {
        running = false
        runCatching { server.close() }
        runCatching { wifiLock.release() }
        stagedFile = null
    }
}
