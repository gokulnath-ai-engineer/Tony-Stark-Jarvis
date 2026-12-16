package com.jarvis.ai

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Send
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import java.util.Locale


data class ChatMessage(val text: String, val isUser: Boolean)

data class ChatRequest(val text: String, val user_id: String = "android_user")

data class TaskRequest(val task: String, val user_id: String = "android_user")

data class ChatResponse(
    val status: String,
    val response: String,
    val intent: String? = null,
    val confidence: Double? = null,
    val error: String? = null,
)

data class HealthResponse(
    val status: String,
    val database: String? = null,
    val llm_backend: String? = null,
)


interface JarvisApiService {
    @POST("api/v1/chat")
    suspend fun sendMessage(@Body request: ChatRequest): ChatResponse

    @POST("api/v1/tasks")
    suspend fun assignTask(@Body request: TaskRequest): Map<String, Any>

    @GET("api/v1/health")
    suspend fun checkHealth(): HealthResponse
}


object RetrofitClient {
    private const val PREFS_NAME = "jarvis_prefs"
    private const val KEY_BASE_URL = "server_base_url"
    private const val DEFAULT_BASE_URL = "http://10.0.2.2:8000/"

    @Volatile
    private var cachedUrl: String = DEFAULT_BASE_URL

    @Volatile
    private var cachedService: JarvisApiService? = null

    fun getBaseUrl(context: Context): String {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        return prefs.getString(KEY_BASE_URL, DEFAULT_BASE_URL) ?: DEFAULT_BASE_URL
    }

    fun setBaseUrl(context: Context, rawUrl: String): String {
        var normalized = rawUrl.trim()
        if (!normalized.startsWith("http://") && !normalized.startsWith("https://")) {
            normalized = "http://$normalized"
        }
        if (!normalized.endsWith("/")) {
            normalized += "/"
        }
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_BASE_URL, normalized)
            .apply()
        cachedUrl = normalized
        cachedService = null
        return normalized
    }

    fun getInstance(context: Context): JarvisApiService {
        val url = getBaseUrl(context)
        val existing = cachedService
        if (existing != null && cachedUrl == url) {
            return existing
        }
        val created = Retrofit.Builder()
            .baseUrl(url)
            .addConverterFactory(GsonConverterFactory.create())
            .build()
            .create(JarvisApiService::class.java)
        cachedUrl = url
        cachedService = created
        return created
    }
}


class ChatViewModel : ViewModel() {
    private val _messages = MutableStateFlow(
        listOf(ChatMessage("JARVIS online. Say 'Hey Dude' or type any task.", isUser = false))
    )
    val messages = _messages.asStateFlow()

    private val _isListening = MutableStateFlow(false)
    val isListening = _isListening.asStateFlow()

    private val _backendStatus = MutableStateFlow("Checking...")
    val backendStatus = _backendStatus.asStateFlow()

    fun setListening(listening: Boolean) {
        _isListening.value = listening
    }

    suspend fun refreshHealth(context: Context) {
        try {
            val health = RetrofitClient.getInstance(context).checkHealth()
            _backendStatus.value = "Online (${health.llm_backend ?: "ready"})"
        } catch (_: Exception) {
            _backendStatus.value = "Offline"
        }
    }

    suspend fun sendToJarvis(
        context: Context,
        text: String,
        onReply: ((String) -> Unit)? = null,
    ) {
        val wakeRegex = Regex("^(?:hey|hi|hyy|ok|okay)?\\s*(?:dude|jarvis)[,:\\s]*(.*)$", RegexOption.IGNORE_CASE)
        val trimmed = text.trim()
        val match = wakeRegex.find(trimmed)
        val commandText = match?.groupValues?.getOrNull(1)?.trim()?.ifEmpty { "hi" } ?: trimmed
        if (commandText.isEmpty()) return

        _messages.value = _messages.value + ChatMessage(commandText, isUser = true)

        try {
            val result = RetrofitClient.getInstance(context).sendMessage(ChatRequest(commandText))
            val reply = result.response.ifBlank {
                result.error ?: "JARVIS returned an empty response."
            }
            _messages.value = _messages.value + ChatMessage(reply, isUser = false)
            _backendStatus.value = "Online"
            onReply?.invoke(reply)
        } catch (_: Exception) {
            val err = "Unable to reach JARVIS backend at ${RetrofitClient.getBaseUrl(context)}"
            _messages.value = _messages.value + ChatMessage(err, isUser = false)
            _backendStatus.value = "Offline"
        }
    }
}


@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun JarvisApp(
    viewModel: ChatViewModel = viewModel(),
    onMicClick: () -> Unit,
    onSpeakReply: (String) -> Unit,
) {
    val context = LocalContext.current
    val messages by viewModel.messages.collectAsState()
    val isListening by viewModel.isListening.collectAsState()
    val backendStatus by viewModel.backendStatus.collectAsState()
    var inputText by remember { mutableStateOf("") }
    var showSettings by remember { mutableStateOf(false) }
    var serverUrlInput by remember { mutableStateOf(RetrofitClient.getBaseUrl(context)) }
    val scope = rememberCoroutineScope()

    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = Color(0xFF67E8F9),
            secondary = Color(0xFF22D3EE),
            background = Color(0xFF020617),
            surface = Color(0xFF0F172A),
        )
    ) {
        Scaffold(
            topBar = {
                CenterAlignedTopAppBar(
                    title = {
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            Text(
                                text = "JARVIS Mobile",
                                fontWeight = FontWeight.Bold,
                                color = Color(0xFF67E8F9),
                            )
                            Text(
                                text = backendStatus,
                                fontSize = 11.sp,
                                color = Color(0xFF94A3B8),
                            )
                        }
                    },
                    actions = {
                        IconButton(onClick = { showSettings = true }) {
                            Icon(
                                imageVector = Icons.Default.Settings,
                                contentDescription = "Server Settings",
                                tint = Color(0xFF67E8F9),
                            )
                        }
                    },
                    colors = TopAppBarDefaults.centerAlignedTopAppBarColors(
                        containerColor = Color(0xFF020617),
                    ),
                )
            },
            containerColor = Color(0xFF020617),
        ) { padding ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(padding)
                    .padding(16.dp),
            ) {
                LazyColumn(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    items(messages) { message ->
                        ChatBubble(message = message)
                    }
                }

                Spacer(modifier = Modifier.height(10.dp))

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    listOf("What time is it?", "Battery status", "System info", "Organize downloads").forEach { quick ->
                        AssistChip(
                            onClick = {
                                scope.launch {
                                    viewModel.sendToJarvis(context, quick, onSpeakReply)
                                }
                            },
                            label = { Text(quick, fontSize = 12.sp) },
                        )
                    }
                }

                Spacer(modifier = Modifier.height(10.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    OutlinedTextField(
                        value = inputText,
                        onValueChange = { inputText = it },
                        modifier = Modifier.weight(1f),
                        placeholder = {
                            Text("Say 'Hey Dude' or assign work...")
                        },
                        shape = RoundedCornerShape(18.dp),
                        singleLine = false,
                        maxLines = 3,
                    )

                    Spacer(modifier = Modifier.width(8.dp))

                    FloatingActionButton(
                        onClick = {
                            val message = inputText.trim()
                            if (message.isNotEmpty()) {
                                inputText = ""
                                scope.launch {
                                    viewModel.sendToJarvis(context, message, onSpeakReply)
                                }
                            }
                        },
                        containerColor = Color(0xFF67E8F9),
                        shape = CircleShape,
                    ) {
                        Icon(
                            imageVector = Icons.Default.Send,
                            contentDescription = "Send",
                            tint = Color.Black,
                        )
                    }

                    Spacer(modifier = Modifier.width(8.dp))

                    FloatingActionButton(
                        onClick = onMicClick,
                        containerColor = if (isListening) Color(0xFFEF4444) else Color(0xFF22D3EE),
                        shape = CircleShape,
                    ) {
                        Icon(
                            imageVector = Icons.Default.Mic,
                            contentDescription = "Speak",
                            tint = Color.Black,
                        )
                    }
                }

                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    text = if (isListening) "Listening..." else "Tap mic or use Server Settings for PC LAN IP",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp,
                )
            }
        }

        if (showSettings) {
            AlertDialog(
                onDismissRequest = { showSettings = false },
                title = { Text("JARVIS PC Server URL") },
                text = {
                    OutlinedTextField(
                        value = serverUrlInput,
                        onValueChange = { serverUrlInput = it },
                        label = { Text("e.g. http://192.168.1.10:8000/") },
                        singleLine = true,
                    )
                },
                confirmButton = {
                    TextButton(
                        onClick = {
                            serverUrlInput = RetrofitClient.setBaseUrl(context, serverUrlInput)
                            showSettings = false
                            scope.launch { viewModel.refreshHealth(context) }
                        }
                    ) {
                        Text("Save")
                    }
                },
                dismissButton = {
                    TextButton(onClick = { showSettings = false }) {
                        Text("Cancel")
                    }
                },
            )
        }
    }
}


@Composable
private fun ChatBubble(message: ChatMessage) {
    Box(
        modifier = Modifier.fillMaxWidth(),
        contentAlignment = if (message.isUser) Alignment.CenterEnd else Alignment.CenterStart,
    ) {
        Surface(
            color = if (message.isUser) Color(0xFF0EA5E9) else Color(0xFF1E293B),
            shape = RoundedCornerShape(16.dp),
        ) {
            Text(
                text = message.text,
                modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                color = Color.White,
                fontSize = 15.sp,
            )
        }
    }
}


class MainActivity : ComponentActivity() {
    private lateinit var speechRecognizer: SpeechRecognizer
    private var tts: TextToSpeech? = null
    private lateinit var activeViewModel: ChatViewModel

    private val requestPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { isGranted ->
        if (!isGranted) {
            Toast.makeText(this, "Microphone permission is required", Toast.LENGTH_SHORT).show()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        checkPermission()
        speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this)
        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.US
            }
        }

        setContent {
            val viewModel: ChatViewModel = viewModel()
            activeViewModel = viewModel
            lifecycleScope.launch { viewModel.refreshHealth(this@MainActivity) }
            JarvisApp(
                viewModel = viewModel,
                onMicClick = { startListening(viewModel) },
                onSpeakReply = { reply ->
                    tts?.speak(reply, TextToSpeech.QUEUE_FLUSH, null, "jarvis_reply")
                },
            )
        }
    }

    private fun checkPermission() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    private fun startListening(viewModel: ChatViewModel) {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Toast.makeText(this, "Speech recognition is not available", Toast.LENGTH_SHORT).show()
            return
        }

        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(
                RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
            )
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault())
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        }

        speechRecognizer.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {
                viewModel.setListening(true)
            }

            override fun onBeginningOfSpeech() = Unit
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit

            override fun onEndOfSpeech() {
                viewModel.setListening(false)
            }

            override fun onError(error: Int) {
                viewModel.setListening(false)
            }

            override fun onResults(results: Bundle?) {
                viewModel.setListening(false)
                val text = results
                    ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    ?.firstOrNull()
                    ?.trim()

                if (!text.isNullOrEmpty()) {
                    lifecycleScope.launch {
                        viewModel.sendToJarvis(this@MainActivity, text) { reply ->
                            tts?.speak(reply, TextToSpeech.QUEUE_FLUSH, null, "jarvis_reply")
                        }
                    }
                }
            }

            override fun onPartialResults(partialResults: Bundle?) = Unit
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })

        speechRecognizer.startListening(intent)
    }

    override fun onDestroy() {
        if (::speechRecognizer.isInitialized) {
            speechRecognizer.destroy()
        }
        tts?.shutdown()
        super.onDestroy()
    }
}
