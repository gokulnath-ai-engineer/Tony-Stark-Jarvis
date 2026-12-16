import { useState, useEffect, useRef, useCallback } from 'react'
import orbImg from './assets/orb.png'
import './index.css'

function resolveApiBaseUrl() {
  if (import.meta.env.VITE_API_BASE_URL) {
    return import.meta.env.VITE_API_BASE_URL.replace(/\/+$/, '')
  }
  if (typeof window !== 'undefined') {
    const { protocol, hostname, port } = window.location
    if (port === '8000' || port === '') {
      return `${protocol}//${hostname}${port ? `:${port}` : ''}`
    }
    return `${protocol}//${hostname}:8000`
  }
  return 'http://localhost:8000'
}

const API_BASE_URL = resolveApiBaseUrl()
const USER_ID = 'default_user'
const WAKE_REGEX = /\b(?:hey|hi|hyy|ok|okay)?\s*(?:dude|jarvis)\b[,:]?\s*(.*)/i

function formatUptime(totalSeconds) {
  if (typeof totalSeconds !== 'number' || Number.isNaN(totalSeconds)) {
    return '--:--:--'
  }
  const hrs = String(Math.floor(totalSeconds / 3600)).padStart(2, '0')
  const mins = String(Math.floor((totalSeconds % 3600) / 60)).padStart(2, '0')
  const secs = String(totalSeconds % 60).padStart(2, '0')
  return `${hrs}:${mins}:${secs}`
}

function playWakeChime() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext
    if (!AudioCtx) return
    const ctx = new AudioCtx()
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.type = 'sine'
    osc.frequency.setValueAtTime(660, ctx.currentTime)
    osc.frequency.exponentialRampToValueAtTime(1120, ctx.currentTime + 0.14)
    gain.gain.setValueAtTime(0.08, ctx.currentTime)
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.22)
    osc.connect(gain)
    gain.connect(ctx.destination)
    osc.start()
    osc.stop(ctx.currentTime + 0.23)
  } catch {
    // Ignore audio context restrictions
  }
}

function App() {
  const [messages, setMessages] = useState([
    { id: 'init', sender: 'jarvis', text: 'Online and ready. Say "Hey Dude" or enter a command below.' }
  ])
  const [inputText, setInputText] = useState('')
  const [isRecording, setIsRecording] = useState(false)
  const [wakeWordActive, setWakeWordActive] = useState(false)
  const [isSending, setIsSending] = useState(false)
  const [voiceOutput, setVoiceOutput] = useState(true)
  const [taskMode, setTaskMode] = useState(false)
  const [mobileTab, setMobileTab] = useState('chat') // chat | sys | logs
  const [tasks, setTasks] = useState([])
  const [mobileInfo, setMobileInfo] = useState(null)
  const [showMobileModal, setShowMobileModal] = useState(false)
  const [logs, setLogs] = useState([
    '[SYS] Initializing JARVIS Neural HUD...',
    `[SYS] Connected endpoint: ${API_BASE_URL}`
  ])
  const [systemStats, setSystemStats] = useState({
    backendOnline: false,
    cpu: '--',
    memory: '--',
    battery: '--',
    network: '--',
    dbStatus: 'pending',
    llmBackend: 'checking',
    sttAvailable: false,
    autostartEnabled: false,
    uptime: '--:--:--'
  })

  const chatEndRef = useRef(null)
  const recognitionRef = useRef(null)
  const wakeRecognitionRef = useRef(null)
  const wakeActiveRef = useRef(false)
  const mediaRecorderRef = useRef(null)
  const audioChunksRef = useRef([])
  const voiceOutputRef = useRef(voiceOutput)

  useEffect(() => {
    voiceOutputRef.current = voiceOutput
  }, [voiceOutput])

  useEffect(() => {
    wakeActiveRef.current = wakeWordActive
  }, [wakeWordActive])

  const appendLog = useCallback((entry) => {
    const stamp = new Date().toLocaleTimeString([], { hour12: false })
    setLogs(prev => [...prev.slice(-14), `[${stamp}] ${entry}`])
  }, [])

  const speakText = useCallback((text) => {
    if (!voiceOutputRef.current || typeof window === 'undefined' || !('speechSynthesis' in window)) {
      return
    }
    try {
      window.speechSynthesis.cancel()
      const utterance = new SpeechSynthesisUtterance(text)
      utterance.rate = 1.04
      window.speechSynthesis.speak(utterance)
    } catch {
      // Ignore browser TTS restriction errors
    }
  }, [])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const fetchTasks = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/tasks`)
      if (!res.ok) return
      const data = await res.json()
      if (Array.isArray(data.tasks)) {
        setTasks(data.tasks)
      }
    } catch {
      // Ignore transient errors
    }
  }, [])

  useEffect(() => {
    let active = true

    const loadInitial = async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/history/${USER_ID}`)
        if (res.ok) {
          const rows = await res.json()
          if (active && Array.isArray(rows) && rows.length > 0) {
            const hydrated = []
            for (const item of rows) {
              hydrated.push({ id: `u-${item.id}`, sender: 'user', text: item.message })
              hydrated.push({
                id: `j-${item.id}`,
                sender: 'jarvis',
                text: item.response,
                intent: item.intent
              })
            }
            setMessages(hydrated)
            appendLog(`Loaded ${rows.length} conversation turn(s).`)
          }
        }
      } catch {
        // Backend may still be booting
      }
      fetchTasks()
    }

    loadInitial()
    return () => {
      active = false
    }
  }, [appendLog, fetchTasks])

  useEffect(() => {
    const checkHealth = async () => {
      const started = performance.now()
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/health`)
        const latencyMs = Math.round(performance.now() - started)
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const data = await res.json()
        const memText =
          data.memory_used_gb != null && data.memory_total_gb != null
            ? `${data.memory_used_gb}GB/${data.memory_total_gb}GB`
            : '--'
        const batText =
          data.battery_percent != null
            ? `${data.battery_percent}%${data.battery_plugged ? '⚡' : ''}`
            : 'AC'
        setSystemStats({
          backendOnline: true,
          cpu: data.cpu_percent != null ? `${data.cpu_percent}%` : '--',
          memory: memText,
          battery: batText,
          network: `${latencyMs}ms`,
          dbStatus: data.database || 'offline',
          llmBackend: data.llm_backend || 'offline',
          sttAvailable: Boolean(data.stt_available),
          autostartEnabled: Boolean(data.autostart_enabled),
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

  const sendMessageText = useCallback(async (rawText, forceTask = false) => {
    const trimmed = rawText.trim()
    if (!trimmed || isSending) return

    const useTaskRunner = forceTask || taskMode
    const userMsg = {
      id: Date.now(),
      sender: 'user',
      text: useTaskRunner ? `[TASK] ${trimmed}` : trimmed
    }
    setMessages(prev => [...prev, userMsg])
    setInputText('')
    setIsSending(true)
    appendLog(`${useTaskRunner ? 'TASK' : 'CMD'} -> "${trimmed}"`)

    try {
      const endpoint = useTaskRunner ? '/api/v1/tasks' : '/api/v1/chat'
      const bodyPayload = useTaskRunner
        ? { task: trimmed, user_id: USER_ID }
        : { text: trimmed, user_id: USER_ID }

      const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(bodyPayload)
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

      if (useTaskRunner && data.task) {
        const taskRec = data.task
        const stepsText = (taskRec.steps || []).join('\n')
        const fullReply = stepsText
          ? `${taskRec.result}\n\nSteps:\n${stepsText}`
          : taskRec.result
        appendLog(`TASK [${taskRec.status.toUpperCase()}] -> ${taskRec.title}`)
        setMessages(prev => [
          ...prev,
          { id: Date.now() + 1, sender: 'jarvis', text: fullReply, intent: 'autonomous_task' }
        ])
        speakText(taskRec.result)
        fetchTasks()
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
  }, [appendLog, fetchTasks, isSending, speakText, taskMode])

  // Continuous "Hey Dude" wake-word listener in browser/mobile
  useEffect(() => {
    const SpeechRecognition =
      typeof window !== 'undefined' &&
      (window.SpeechRecognition || window.webkitSpeechRecognition)

    if (!wakeWordActive || !SpeechRecognition) {
      if (wakeRecognitionRef.current) {
        try {
          wakeRecognitionRef.current.stop()
        } catch {
          // ignore
        }
        wakeRecognitionRef.current = null
      }
      return
    }

    const recognition = new SpeechRecognition()
    recognition.lang = 'en-US'
    recognition.continuous = true
    recognition.interimResults = false

    let awaitingCommand = false

    recognition.onresult = (event) => {
      const last = event.results[event.results.length - 1]
      if (!last || !last.isFinal) return
      const spoken = last[0]?.transcript?.trim() || ''
      if (!spoken) return

      const match = spoken.match(WAKE_REGEX)
      if (match) {
        playWakeChime()
        const inlineCmd = (match[1] || '').trim()
        if (inlineCmd) {
          appendLog(`WAKE("Hey Dude") -> "${inlineCmd}"`)
          awaitingCommand = false
          sendMessageText(inlineCmd)
        } else {
          awaitingCommand = true
          appendLog('WAKE("Hey Dude") -> Listening for command...')
          speakText('Yes Boss, listening.')
        }
      } else if (awaitingCommand) {
        awaitingCommand = false
        appendLog(`VOICE -> "${spoken}"`)
        sendMessageText(spoken)
      }
    }

    recognition.onerror = (ev) => {
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
        appendLog('WAKE ERR <- Microphone permission denied.')
        setWakeWordActive(false)
      }
    }

    recognition.onend = () => {
      if (wakeActiveRef.current) {
        setTimeout(() => {
          if (wakeActiveRef.current) {
            try {
              recognition.start()
            } catch {
              // ignore restart error
            }
          }
        }, 350)
      }
    }

    wakeRecognitionRef.current = recognition
    try {
      recognition.start()
      appendLog('WAKE -> Always-on "Hey Dude" listener ACTIVE.')
    } catch {
      appendLog('WAKE ERR <- Could not start continuous listener.')
      setWakeWordActive(false)
    }

    return () => {
      try {
        recognition.stop()
      } catch {
        // ignore
      }
      wakeRecognitionRef.current = null
    }
  }, [appendLog, sendMessageText, speakText, wakeWordActive])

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

  const handleToggleAutostart = async () => {
    try {
      const nextState = !systemStats.autostartEnabled
      const res = await fetch(`${API_BASE_URL}/api/v1/autostart`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: nextState })
      })
      if (res.ok) {
        const data = await res.json()
        setSystemStats(prev => ({ ...prev, autostartEnabled: Boolean(data.enabled) }))
        appendLog(`Boot Auto-Start ${data.enabled ? 'ENABLED' : 'DISABLED'}.`)
      }
    } catch {
      appendLog('ERR <- Could not update Boot Auto-Start.')
    }
  }

  const openMobileConnect = async () => {
    setShowMobileModal(true)
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/mobile/info`)
      if (res.ok) {
        const data = await res.json()
        setMobileInfo(data)
      }
    } catch {
      appendLog('ERR <- Could not fetch Mobile Connect info.')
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
        appendLog('VOX -> Listening for single command...')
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
        <div className="mobile-tabs">
          <button
            type="button"
            className={`tab-btn ${mobileTab === 'chat' ? 'active' : ''}`}
            onClick={() => setMobileTab('chat')}
          >
            HUD
          </button>
          <button
            type="button"
            className={`tab-btn ${mobileTab === 'sys' ? 'active' : ''}`}
            onClick={() => setMobileTab('sys')}
          >
            SYSTEM
          </button>
          <button
            type="button"
            className={`tab-btn ${mobileTab === 'logs' ? 'active' : ''}`}
            onClick={() => setMobileTab('logs')}
          >
            TASKS
          </button>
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
            <div className="status-dot"></div>
            <span>BAT: {systemStats.battery}</span>
          </div>
          <div className="status-item">
            <div className={`status-dot ${systemStats.dbStatus === 'online' ? '' : 'offline'}`}></div>
            <span>DB: {String(systemStats.dbStatus).toUpperCase()}</span>
          </div>
        </div>
      </header>

      <aside className={`sidebar-left ${mobileTab === 'sys' ? 'mobile-visible' : ''}`}>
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
          <p className="panel-line">AUTO-BOOT: {systemStats.autostartEnabled ? 'ON' : 'OFF'}</p>
        </div>
        <div className="panel">
          <h3>Quick Protocols</h3>
          <div className="quick-actions">
            {[
              { label: 'What time is it?', task: false },
              { label: 'Battery status', task: false },
              { label: 'Organize Downloads', task: true },
              { label: 'System info', task: false },
              { label: 'Show my notes', task: false }
            ].map((item) => (
              <button
                key={item.label}
                type="button"
                className="quick-btn"
                disabled={isSending}
                onClick={() => sendMessageText(item.label, item.task)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      </aside>

      <main className={`main-content ${mobileTab === 'chat' ? 'mobile-visible' : ''}`}>
        <div className={`orb-container ${wakeWordActive || isRecording ? 'listening' : ''}`}>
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
              <div className="message-body">{msg.text}</div>
            </div>
          ))}
          {isSending && (
            <div className="message jarvis">
              <div className="message-meta">A.I. Transmission</div>
              Executing neural protocol...
            </div>
          )}
          <div ref={chatEndRef} />
        </div>
      </main>

      <aside className={`sidebar-right ${mobileTab === 'logs' ? 'mobile-visible' : ''}`}>
        <div className="panel">
          <h3>Control Deck</h3>
          <div className="quick-actions">
            <button
              type="button"
              className={`quick-btn ${wakeWordActive ? 'active' : ''}`}
              onClick={() => setWakeWordActive(w => !w)}
            >
              Hey Dude Wake: {wakeWordActive ? 'LISTENING' : 'OFF'}
            </button>
            <button
              type="button"
              className={`quick-btn ${taskMode ? 'active' : ''}`}
              onClick={() => setTaskMode(t => !t)}
            >
              Work / Task Mode: {taskMode ? 'ON' : 'OFF'}
            </button>
            <button
              type="button"
              className={`quick-btn ${voiceOutput ? 'active' : ''}`}
              onClick={() => setVoiceOutput(v => !v)}
            >
              Voice Output: {voiceOutput ? 'ON' : 'OFF'}
            </button>
            <button
              type="button"
              className={`quick-btn ${systemStats.autostartEnabled ? 'active' : ''}`}
              onClick={handleToggleAutostart}
            >
              Boot Auto-Start: {systemStats.autostartEnabled ? 'ENABLED' : 'OFF'}
            </button>
            <button type="button" className="quick-btn" onClick={openMobileConnect}>
              Mobile Connect (QR)
            </button>
            <button type="button" className="quick-btn" onClick={handleClearHistory}>
              Clear Chat History
            </button>
          </div>
        </div>
        <div className="panel logs-panel">
          <h3>Tasks & Telemetry ({tasks.length})</h3>
          <div className="logs-body">
            {tasks.slice(0, 3).map((t) => (
              <div key={t.id} className="log-line task-line">
                [{t.status.toUpperCase()}] {t.title}
              </div>
            ))}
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
          className={`voice-btn ${isRecording || wakeWordActive ? 'active' : ''}`}
          onClick={toggleRecording}
          title={isRecording ? 'Stop listening' : 'Speak command'}
        >
          <span style={{ color: '#030a16', fontWeight: 'bold' }}>🎤</span>
        </button>
        <form className="input-wrapper" onSubmit={handleSend}>
          <input
            type="text"
            placeholder={
              taskMode
                ? 'ASSIGN WORK (e.g. Create Python script on Desktop, Organize Downloads)...'
                : 'ACCESS PROTOCOL / SAY "HEY DUDE" OR ENTER COMMAND...'
            }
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

      {showMobileModal && (
        <div className="modal-backdrop" onClick={() => setShowMobileModal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3>Mobile Control Link</h3>
            <p className="panel-line">
              Connect your phone to the same Wi-Fi and scan or open this URL:
            </p>
            <code className="mobile-url-box">
              {mobileInfo?.mobile_url || API_BASE_URL}
            </code>
            {mobileInfo?.qr_svg_data_uri && (
              <img
                src={mobileInfo.qr_svg_data_uri}
                alt="JARVIS Mobile QR"
                className="qr-preview"
              />
            )}
            <p className="panel-line" style={{ opacity: 0.75 }}>
              Add to Home Screen in Chrome/Safari to install JARVIS Mobile PWA.
            </p>
            <button
              type="button"
              className="quick-btn active"
              style={{ textAlign: 'center', marginTop: '0.5rem' }}
              onClick={() => setShowMobileModal(false)}
            >
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

export default App
