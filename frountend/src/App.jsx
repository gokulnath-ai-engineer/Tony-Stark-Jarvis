import { useState, useEffect, useRef, useCallback } from 'react'
import orbImg from './assets/orb.png'
import './index.css'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
const USER_ID = 'default_user'

function formatUptime(totalSeconds) {
  if (typeof totalSeconds !== 'number' || Number.isNaN(totalSeconds)) {
    return '--:--:--'
  }
  const hrs = String(Math.floor(totalSeconds / 3600)).padStart(2, '0')
  const mins = String(Math.floor((totalSeconds % 3600) / 60)).padStart(2, '0')
  const secs = String(totalSeconds % 60).padStart(2, '0')
  return `${hrs}:${mins}:${secs}`
}

function App() {
  const [messages, setMessages] = useState([
    { id: 'init', sender: 'jarvis', text: 'Online and ready. How can I help you today?' }
  ])
  const [inputText, setInputText] = useState('')
  const [isRecording, setIsRecording] = useState(false)
  const [isSending, setIsSending] = useState(false)
  const [voiceOutput, setVoiceOutput] = useState(false)
  const [logs, setLogs] = useState([
    '[SYS] Initializing HUD interface...',
    `[SYS] Target backend: ${API_BASE_URL}`
  ])
  const [systemStats, setSystemStats] = useState({
    backendOnline: false,
    cpu: '--',
    memory: '--',
    network: '--',
    dbStatus: 'pending',
    llmBackend: 'checking',
    sttAvailable: false,
    uptime: '--:--:--'
  })

  const chatEndRef = useRef(null)
  const recognitionRef = useRef(null)
  const mediaRecorderRef = useRef(null)
  const audioChunksRef = useRef([])
  const voiceOutputRef = useRef(voiceOutput)

  useEffect(() => {
    voiceOutputRef.current = voiceOutput
  }, [voiceOutput])

  const appendLog = useCallback((entry) => {
    const stamp = new Date().toLocaleTimeString([], { hour12: false })
    setLogs(prev => [...prev.slice(-11), `[${stamp}] ${entry}`])
  }, [])

  const speakText = useCallback((text) => {
    if (!voiceOutputRef.current || typeof window === 'undefined' || !('speechSynthesis' in window)) {
      return
    }
    try {
      window.speechSynthesis.cancel()
      const utterance = new SpeechSynthesisUtterance(text)
      utterance.rate = 1.02
      window.speechSynthesis.speak(utterance)
    } catch {
      // Ignore browser TTS restriction errors
    }
  }, [])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  useEffect(() => {
    let active = true

    const loadHistory = async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/history/${USER_ID}`)
        if (!res.ok) return
        const rows = await res.json()
        if (!active || !Array.isArray(rows) || rows.length === 0) return

        const hydrated = []
        for (const item of rows) {
          hydrated.push({
            id: `u-${item.id}`,
            sender: 'user',
            text: item.message
          })
          hydrated.push({
            id: `j-${item.id}`,
            sender: 'jarvis',
            text: item.response,
            intent: item.intent
          })
        }
        setMessages(hydrated)
        appendLog(`Loaded ${rows.length} conversation turn(s) from DB.`)
      } catch {
        // Backend may still be booting
      }
    }

    loadHistory()
    return () => {
      active = false
    }
  }, [appendLog])

  useEffect(() => {
    const checkHealth = async () => {
      const started = performance.now()
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/health`)
        const latencyMs = Math.round(performance.now() - started)
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`)
        }
        const data = await res.json()
        const memText =
          data.memory_used_gb != null && data.memory_total_gb != null
            ? `${data.memory_used_gb}GB/${data.memory_total_gb}GB`
            : '--'
        setSystemStats({
          backendOnline: true,
          cpu: data.cpu_percent != null ? `${data.cpu_percent}%` : '--',
          memory: memText,
          network: `${latencyMs}ms`,
          dbStatus: data.database || 'offline',
          llmBackend: data.llm_backend || 'offline',
          sttAvailable: Boolean(data.stt_available),
          uptime: formatUptime(data.uptime_seconds)
        })
      } catch {
        setSystemStats(prev => ({
          ...prev,
          backendOnline: false,
          network: 'offline',
          dbStatus: 'offline',
          llmBackend: 'offline'
        }))
      }
    }

    checkHealth()
    const interval = setInterval(checkHealth, 5000)
    return () => clearInterval(interval)
  }, [])

  const sendMessageText = useCallback(async (rawText) => {
    const trimmed = rawText.trim()
    if (!trimmed || isSending) return

    const userMsg = { id: Date.now(), sender: 'user', text: trimmed }
    setMessages(prev => [...prev, userMsg])
    setInputText('')
    setIsSending(true)
    appendLog(`CMD -> "${trimmed}"`)

    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: trimmed, user_id: USER_ID })
      })
      const data = await response.json()

      if (!response.ok) {
        const errMsg = data.detail || data.error || `Request failed (${response.status})`
        appendLog(`ERR <- ${errMsg}`)
        setMessages(prev => [
          ...prev,
          { id: Date.now() + 1, sender: 'jarvis', text: `Error: ${errMsg}` }
        ])
        return
      }

      const replyText =
        data.response || data.message || "I'm sorry, I couldn't process that request."
      appendLog(`RES <- [${data.intent || 'chat'}] (${Math.round((data.confidence || 0) * 100)}%)`)
      setMessages(prev => [
        ...prev,
        {
          id: Date.now() + 1,
          sender: 'jarvis',
          text: replyText,
          intent: data.intent
        }
      ])
      speakText(replyText)
    } catch {
      appendLog('ERR <- Neural core unreachable.')
      setMessages(prev => [
        ...prev,
        {
          id: Date.now() + 1,
          sender: 'jarvis',
          text: 'Error communicating with the neural core. Please check backend connection.'
        }
      ])
    } finally {
      setIsSending(false)
    }
  }, [appendLog, isSending, speakText])

  const handleSend = (e) => {
    if (e && e.preventDefault) e.preventDefault()
    sendMessageText(inputText)
  }

  const handleClearHistory = async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/history/${USER_ID}`, {
        method: 'DELETE'
      })
      if (res.ok) {
        setMessages([
          { id: 'init', sender: 'jarvis', text: 'History cleared. Ready for new commands.' }
        ])
        appendLog('Conversation history cleared.')
      }
    } catch {
      appendLog('ERR <- Failed to clear history.')
    }
  }

  const uploadVoiceBlob = async (blob) => {
    const formData = new FormData()
    formData.append('file', blob, 'recording.webm')
    formData.append('user_id', USER_ID)

    setIsSending(true)
    appendLog('VOX -> Uploading audio to backend STT...')
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/voice`, {
        method: 'POST',
        body: formData
      })
      const data = await res.json()
      if (!res.ok) {
        const errMsg = data.detail || data.error || 'Voice transcription failed.'
        appendLog(`VOX ERR <- ${errMsg}`)
        setMessages(prev => [...prev, { id: Date.now(), sender: 'jarvis', text: errMsg }])
        return
      }
      if (data.text_transcribed) {
        setMessages(prev => [...prev, { id: Date.now(), sender: 'user', text: data.text_transcribed }])
      }
      if (data.response) {
        setMessages(prev => [
          ...prev,
          { id: Date.now() + 1, sender: 'jarvis', text: data.response, intent: data.intent }
        ])
        speakText(data.response)
      }
    } catch {
      appendLog('VOX ERR <- Voice endpoint unreachable.')
    } finally {
      setIsSending(false)
    }
  }

  const toggleRecording = async () => {
    if (isRecording) {
      if (recognitionRef.current) {
        recognitionRef.current.stop()
        recognitionRef.current = null
      }
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
        mediaRecorderRef.current.stop()
      }
      setIsRecording(false)
      return
    }

    const SpeechRecognition =
      typeof window !== 'undefined' &&
      (window.SpeechRecognition || window.webkitSpeechRecognition)

    if (SpeechRecognition) {
      try {
        const recognition = new SpeechRecognition()
        recognition.lang = 'en-US'
        recognition.interimResults = false
        recognition.maxAlternatives = 1

        recognition.onresult = (event) => {
          const transcript = event.results?.[0]?.[0]?.transcript?.trim()
          if (transcript) {
            appendLog(`VOX -> "${transcript}"`)
            sendMessageText(transcript)
          }
        }
        recognition.onerror = (event) => {
          appendLog(`VOX ERR <- ${event.error || 'speech recognition error'}`)
          setIsRecording(false)
        }
        recognition.onend = () => {
          setIsRecording(false)
          recognitionRef.current = null
        }

        recognitionRef.current = recognition
        setIsRecording(true)
        appendLog('VOX -> Listening via browser speech recognition...')
        recognition.start()
        return
      } catch {
        setIsRecording(false)
      }
    }

    if (
      systemStats.sttAvailable &&
      navigator.mediaDevices &&
      navigator.mediaDevices.getUserMedia &&
      typeof MediaRecorder !== 'undefined'
    ) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
        const recorder = new MediaRecorder(stream)
        audioChunksRef.current = []

        recorder.ondataavailable = (event) => {
          if (event.data.size > 0) {
            audioChunksRef.current.push(event.data)
          }
        }
        recorder.onstop = () => {
          stream.getTracks().forEach(track => track.stop())
          const blob = new Blob(audioChunksRef.current, { type: 'audio/webm' })
          if (blob.size > 0) {
            uploadVoiceBlob(blob)
          }
        }

        mediaRecorderRef.current = recorder
        recorder.start()
        setIsRecording(true)
        appendLog('VOX -> Recording microphone audio...')
        return
      } catch {
        appendLog('VOX ERR <- Microphone access denied.')
        return
      }
    }

    appendLog('VOX <- Browser speech recognition unavailable. Type your command below.')
  }

  return (
    <div className="jarvis-container">
      <header>
        <div className="logo-section">
          <h1>JARVIS MK-II</h1>
        </div>
        <div className="system-status">
          <div className="status-item">
            <div className={`status-dot ${systemStats.backendOnline ? '' : 'offline'}`}></div>
            <span>API: {systemStats.backendOnline ? systemStats.network : 'OFFLINE'}</span>
          </div>
          <div className="status-item">
            <div className="status-dot"></div>
            <span>CPU: {systemStats.cpu}</span>
          </div>
          <div className="status-item">
            <div className="status-dot"></div>
            <span>MEM: {systemStats.memory}</span>
          </div>
          <div className="status-item">
            <div className={`status-dot ${systemStats.dbStatus === 'online' ? '' : 'offline'}`}></div>
            <span>DB: {String(systemStats.dbStatus).toUpperCase()}</span>
          </div>
        </div>
      </header>

      <aside className="sidebar-left">
        <div className="panel">
          <h3>Neural Processors</h3>
          <p className="mono-sub">
            LLM: {systemStats.llmBackend.toUpperCase()} // {systemStats.backendOnline ? 'ONLINE' : 'STANDBY'}
          </p>
          <div className="scanner-bar">
            <div className="scanner-beam"></div>
          </div>
        </div>
        <div className="panel">
          <h3>System Core</h3>
          <p className="panel-line">STATUS: {systemStats.backendOnline ? 'CONNECTED' : 'DISCONNECTED'}</p>
          <p className="panel-line">UPTIME: {systemStats.uptime}</p>
          <p className="panel-line">VOICE STT: {systemStats.sttAvailable ? 'READY' : 'BROWSER/TEXT'}</p>
        </div>
        <div className="panel">
          <h3>Quick Protocols</h3>
          <div className="quick-actions">
            {['What time is it?', 'What is the date?', 'System info', 'Show my notes'].map((cmd) => (
              <button
                key={cmd}
                type="button"
                className="quick-btn"
                disabled={isSending}
                onClick={() => sendMessageText(cmd)}
              >
                {cmd}
              </button>
            ))}
          </div>
        </div>
      </aside>

      <main className="main-content">
        <div className="orb-container">
          <div className="orb-ring ring-1"></div>
          <div className="orb-ring ring-2"></div>
          <img src={orbImg} alt="JARVIS core" className="orb-image" />
        </div>

        <div className="chat-window">
          {messages.map((msg) => (
            <div key={msg.id} className={`message ${msg.sender}`}>
              <div className="message-meta">
                {msg.sender === 'jarvis' ? 'A.I. Transmission' : 'User Auth'}
                {msg.intent ? ` • ${msg.intent}` : ''}
              </div>
              {msg.text}
            </div>
          ))}
          {isSending && (
            <div className="message jarvis">
              <div className="message-meta">A.I. Transmission</div>
              Processing neural response...
            </div>
          )}
          <div ref={chatEndRef} />
        </div>
      </main>

      <aside className="sidebar-right">
        <div className="panel">
          <h3>Session Controls</h3>
          <div className="quick-actions">
            <button
              type="button"
              className={`quick-btn ${voiceOutput ? 'active' : ''}`}
              onClick={() => setVoiceOutput(v => !v)}
            >
              Voice Output: {voiceOutput ? 'ON' : 'OFF'}
            </button>
            <button
              type="button"
              className="quick-btn"
              onClick={handleClearHistory}
            >
              Clear Chat History
            </button>
          </div>
        </div>
        <div className="panel logs-panel">
          <h3>Telemetry Logs</h3>
          <div className="logs-body">
            {logs.map((line, idx) => (
              <div key={`${idx}-${line}`} className="log-line">
                {line}
              </div>
            ))}
          </div>
        </div>
      </aside>

      <footer>
        <button
          type="button"
          className={`voice-btn ${isRecording ? 'active' : ''}`}
          onClick={toggleRecording}
          title={isRecording ? 'Stop listening' : 'Speak command'}
        >
          <span style={{ color: '#030a16', fontWeight: 'bold' }}>🎤</span>
        </button>
        <form className="input-wrapper" onSubmit={handleSend}>
          <input
            type="text"
            placeholder="ACCESS PROTOCOL / ENTER COMMAND..."
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            disabled={isSending}
          />
        </form>
        <button
          type="button"
          className="send-btn"
          onClick={handleSend}
          disabled={isSending || !inputText.trim()}
          title="Send command"
        >
          ➤
        </button>
      </footer>
    </div>
  )
}

export default App
