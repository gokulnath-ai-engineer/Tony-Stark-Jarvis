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
  return 'http://127.0.0.1:8000'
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
    osc.frequency.exponentialRampToValueAtTime(1140, ctx.currentTime + 0.14)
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
    {
      id: 'init',
      sender: 'jarvis',
      text: 'JARVIS Red-Blue Core online. Use the Listening Place on the left or assign work in the Work Place on the right.'
    }
  ])
  const [inputText, setInputText] = useState('')
  const [workInput, setWorkInput] = useState('')
  const [isRecording, setIsRecording] = useState(false)
  const [wakeWordActive, setWakeWordActive] = useState(false)
  const [isSending, setIsSending] = useState(false)
  const [voiceOutput, setVoiceOutput] = useState(true)
  const [taskMode, setTaskMode] = useState(false)
  const [mobileTab, setMobileTab] = useState('chat') // chat | listen | work
  const [listenState, setListenState] = useState('STANDBY')
  const [lastHeard, setLastHeard] = useState('Say "Hey Dude" or tap Mic to speak...')
  const [tasks, setTasks] = useState([])
  const [mobileInfo, setMobileInfo] = useState(null)
  const [showMobileModal, setShowMobileModal] = useState(false)
  const [logs, setLogs] = useState([
    '[SYS] Red-Blue Stark HUD initialized.',
    `[SYS] Neural endpoint: ${API_BASE_URL}`
  ])
  const [systemStats, setSystemStats] = useState({
    backendOnline: false,
    cpu: '--',
    memory: '--',
    battery: '--',
    network: '--',
    dbStatus: 'pending',
    llmBackend: 'checking',
    offlineMode: false,
    owner: 'Red',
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
    setLogs(prev => [...prev.slice(-11), `[${stamp}] ${entry}`])
  }, [])

  const speakText = useCallback((text) => {
    if (!voiceOutputRef.current || typeof window === 'undefined' || !('speechSynthesis' in window)) {
      return
    }
    try {
      window.speechSynthesis.cancel()
      const utterance = new SpeechSynthesisUtterance(text)
      utterance.rate = 1.04
      utterance.onstart = () => setListenState('SPEAKING')
      utterance.onend = () => setListenState(wakeActiveRef.current ? 'WAKE ACTIVE' : 'STANDBY')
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
          offlineMode: Boolean(data.offline_mode),
          owner: data.owner || 'Red',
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
      text: useTaskRunner ? `[WORK] ${trimmed}` : trimmed
    }
    setMessages(prev => [...prev, userMsg])
    if (!forceTask) setInputText('')
    setIsSending(true)
    setListenState('WORKING')
    appendLog(`${useTaskRunner ? 'WORK' : 'CMD'} -> "${trimmed}"`)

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
        appendLog(`WORK [${taskRec.status.toUpperCase()}] -> ${taskRec.title}`)
        setMessages(prev => [
          ...prev,
          { id: Date.now() + 1, sender: 'jarvis', text: fullReply, intent: 'worker_task' }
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
      setListenState(wakeActiveRef.current ? 'WAKE ACTIVE' : 'STANDBY')
    }
  }, [appendLog, fetchTasks, isSending, speakText, taskMode])

  // Continuous "Hey Dude" wake-word listener in Listening Place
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
      setListenState(isRecording ? 'LISTENING' : 'STANDBY')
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

      setLastHeard(spoken)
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
          setListenState('LISTENING')
          appendLog('WAKE("Hey Dude") -> Listening for command...')
          speakText('Yes Red, listening.')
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
      setListenState('WAKE ACTIVE')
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
  }, [appendLog, isRecording, sendMessageText, speakText, wakeWordActive])

  const handleSend = (e) => {
    if (e && e.preventDefault) e.preventDefault()
    sendMessageText(inputText)
  }

  const handleAssignWork = (e) => {
    if (e && e.preventDefault) e.preventDefault()
    if (!workInput.trim() || isSending) return
    const workText = workInput
    setWorkInput('')
    sendMessageText(workText, true)
  }

  const handleClearHistory = async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/history/${USER_ID}`, {
        method: 'DELETE'
      })
      if (res.ok) {
        setMessages([
          { id: 'init', sender: 'jarvis', text: 'History cleared. Ready for new work, Red.' }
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
    setListenState('WORKING')
    appendLog('VOX -> Uploading audio to offline/local STT...')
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
        setLastHeard(data.text_transcribed)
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
      setListenState(wakeActiveRef.current ? 'WAKE ACTIVE' : 'STANDBY')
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
      setListenState(wakeActiveRef.current ? 'WAKE ACTIVE' : 'STANDBY')
      return
    }

    const SpeechRecognition =
      typeof window !== 'undefined' &&
      (window.SpeechRecognition || window.webkitSpeechRecognition)

    if (SpeechRecognition && !systemStats.offlineMode) {
      try {
        const recognition = new SpeechRecognition()
        recognition.lang = 'en-US'
        recognition.interimResults = false
        recognition.maxAlternatives = 1

        recognition.onresult = (event) => {
          const transcript = event.results?.[0]?.[0]?.transcript?.trim()
          if (transcript) {
            setLastHeard(transcript)
            appendLog(`VOX -> "${transcript}"`)
            sendMessageText(transcript)
          }
        }
        recognition.onerror = (event) => {
          appendLog(`VOX ERR <- ${event.error || 'speech recognition error'}`)
          setIsRecording(false)
          setListenState('STANDBY')
        }
        recognition.onend = () => {
          setIsRecording(false)
          setListenState(wakeActiveRef.current ? 'WAKE ACTIVE' : 'STANDBY')
          recognitionRef.current = null
        }

        recognitionRef.current = recognition
        setIsRecording(true)
        setListenState('LISTENING')
        appendLog('VOX -> Listening in Listening Place...')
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
        setListenState('LISTENING')
        appendLog('VOX -> Recording offline audio...')
        return
      } catch {
        appendLog('VOX ERR <- Microphone access denied.')
        return
      }
    }

    appendLog('VOX <- Speech input unavailable here. Use text input or desktop voice daemon.')
  }

  return (
    <div className="jarvis-container">
      <header>
        <div className="logo-section">
          <div className="brand-badge">
            <span className="core-dot red"></span>
            <span className="core-dot blue"></span>
          </div>
          <div>
            <h1>JARVIS MK-II</h1>
            <span className="brand-sub">
              OWNER: {String(systemStats.owner).toUpperCase()} • {systemStats.offlineMode ? 'OFFLINE CORE' : systemStats.llmBackend.toUpperCase()}
            </span>
          </div>
        </div>

        <div className="mobile-tabs">
          <button
            type="button"
            className={`tab-btn ${mobileTab === 'listen' ? 'active' : ''}`}
            onClick={() => setMobileTab('listen')}
          >
            LISTEN
          </button>
          <button
            type="button"
            className={`tab-btn ${mobileTab === 'chat' ? 'active' : ''}`}
            onClick={() => setMobileTab('chat')}
          >
            COMMS
          </button>
          <button
            type="button"
            className={`tab-btn ${mobileTab === 'work' ? 'active' : ''}`}
            onClick={() => setMobileTab('work')}
          >
            WORK
          </button>
        </div>

        <div className="system-status">
          <div className="status-item">
            <div className={`status-dot blue ${systemStats.backendOnline ? '' : 'offline'}`}></div>
            <span>API: {systemStats.backendOnline ? systemStats.network : 'OFFLINE'}</span>
          </div>
          <div className="status-item">
            <div className="status-dot red"></div>
            <span>CPU: {systemStats.cpu}</span>
          </div>
          <div className="status-item">
            <div className="status-dot blue"></div>
            <span>RAM: {systemStats.memory}</span>
          </div>
          <div className="status-item">
            <div className="status-dot red"></div>
            <span>BAT: {systemStats.battery}</span>
          </div>
          <div className="status-item">
            <div className={`status-dot blue ${systemStats.dbStatus === 'online' ? '' : 'offline'}`}></div>
            <span>DB: {String(systemStats.dbStatus).toUpperCase()}</span>
          </div>
        </div>
      </header>

      {/* LEFT: JARVIS LISTENING PLACE */}
      <aside className={`sidebar-left ${mobileTab === 'listen' ? 'mobile-visible' : ''}`}>
        <div className="panel listening-place">
          <div className="panel-title-row">
            <h3>JARVIS Listening Place</h3>
            <span className={`state-pill ${listenState.toLowerCase().replace(/\s+/g, '-')}`}>
              {listenState}
            </span>
          </div>

          <div className={`orb-container compact ${isRecording || wakeWordActive ? 'listening' : ''} ${isSending ? 'working' : ''}`}>
            <div className="orb-ring ring-red"></div>
            <div className="orb-ring ring-blue"></div>
            <img src={orbImg} alt="JARVIS Listening Core" className="orb-image" />
          </div>

          <div className={`eq-bars ${isRecording || wakeWordActive || isSending ? 'active' : ''}`}>
            <span /><span /><span /><span /><span /><span /><span /><span />
          </div>

          <div className="heard-box">
            <div className="heard-label">LAST CAPTURED VOICE</div>
            <div className="heard-text">{lastHeard}</div>
          </div>

          <div className="quick-actions" style={{ marginTop: '0.65rem' }}>
            <button
              type="button"
              className={`quick-btn blue-btn ${isRecording ? 'active' : ''}`}
              onClick={toggleRecording}
            >
              {isRecording ? '⏹ Stop Listening' : '🎤 Tap & Speak Command'}
            </button>
            <button
              type="button"
              className={`quick-btn red-btn ${wakeWordActive ? 'active' : ''}`}
              onClick={() => setWakeWordActive(w => !w)}
            >
              Hey Dude Wake: {wakeWordActive ? 'ACTIVE' : 'OFF'}
            </button>
            <button
              type="button"
              className={`quick-btn blue-btn ${voiceOutput ? 'active' : ''}`}
              onClick={() => setVoiceOutput(v => !v)}
            >
              Voice Reply (TTS): {voiceOutput ? 'ON' : 'OFF'}
            </button>
          </div>
        </div>

        <div className="panel">
          <h3>Neural Core Status</h3>
          <p className="panel-line">ENGINE: {systemStats.llmBackend.toUpperCase()} {systemStats.offlineMode ? '(LOCAL)' : ''}</p>
          <p className="panel-line">STT: {systemStats.sttAvailable ? 'READY' : 'BROWSER/CLI'}</p>
          <p className="panel-line">UPTIME: {systemStats.uptime}</p>
          <p className="panel-line">AUTO-BOOT: {systemStats.autostartEnabled ? 'ON' : 'OFF'}</p>
        </div>
      </aside>

      {/* CENTER: CONVERSATION & NEURAL COMMS */}
      <main className={`main-content ${mobileTab === 'chat' ? 'mobile-visible' : ''}`}>
        <div className="comms-header">
          <span className="comms-tag blue">JARVIS // AI WORKER</span>
          <span className="comms-tag red">RED // COMMANDER</span>
        </div>

        <div className="chat-window full">
          {messages.map((msg) => (
            <div key={msg.id} className={`message ${msg.sender}`}>
              <div className="message-meta">
                {msg.sender === 'jarvis' ? 'JARVIS CORE' : String(systemStats.owner).toUpperCase()}
                {msg.intent ? ` • ${msg.intent}` : ''}
              </div>
              <div className="message-body">{msg.text}</div>
            </div>
          ))}
          {isSending && (
            <div className="message jarvis">
              <div className="message-meta">JARVIS CORE</div>
              Working on your request...
            </div>
          )}
          <div ref={chatEndRef} />
        </div>
      </main>

      {/* RIGHT: JARVIS WORK PLACE */}
      <aside className={`sidebar-right ${mobileTab === 'work' ? 'mobile-visible' : ''}`}>
        <div className="panel work-place">
          <div className="panel-title-row">
            <h3>JARVIS Work Place</h3>
            <span className="state-pill work-count">{tasks.length} JOBS</span>
          </div>

          <form className="work-form" onSubmit={handleAssignWork}>
            <input
              type="text"
              className="work-input"
              placeholder="Assign any work (e.g. Create script on Desktop)..."
              value={workInput}
              onChange={(e) => setWorkInput(e.target.value)}
              disabled={isSending}
            />
            <button
              type="submit"
              className="work-submit-btn"
              disabled={isSending || !workInput.trim()}
            >
              RUN WORK
            </button>
          </form>

          <div className="work-presets">
            {[
              { label: 'System Info', cmd: 'system info', task: false },
              { label: 'Battery', cmd: 'battery status', task: false },
              { label: 'Organize Downloads', cmd: 'organize downloads', task: true },
              { label: 'List Desktop', cmd: 'list files on desktop', task: false },
              { label: 'Time & Date', cmd: 'what time is it and what is the date', task: false }
            ].map((item) => (
              <button
                key={item.label}
                type="button"
                className="preset-chip"
                disabled={isSending}
                onClick={() => sendMessageText(item.cmd, item.task)}
              >
                {item.label}
              </button>
            ))}
          </div>

          <div className="task-feed">
            {tasks.length === 0 ? (
              <div className="task-empty">No worker tasks yet. Assign a job above!</div>
            ) : (
              tasks.slice(0, 6).map((t) => (
                <div key={t.id} className={`task-card ${t.status}`}>
                  <div className="task-card-top">
                    <span className="task-title">{t.title}</span>
                    <span className={`task-badge ${t.status}`}>{t.status.toUpperCase()}</span>
                  </div>
                  <div className="task-result">{t.result}</div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="panel logs-panel">
          <h3>System Deck & Logs</h3>
          <div className="deck-actions">
            <button
              type="button"
              className={`preset-chip ${systemStats.autostartEnabled ? 'active' : ''}`}
              onClick={handleToggleAutostart}
            >
              Boot: {systemStats.autostartEnabled ? 'ON' : 'OFF'}
            </button>
            <button type="button" className="preset-chip" onClick={openMobileConnect}>
              Mobile QR
            </button>
            <button type="button" className="preset-chip" onClick={handleClearHistory}>
              Clear Chat
            </button>
          </div>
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
          className={`voice-btn ${isRecording || wakeWordActive ? 'active' : ''}`}
          onClick={toggleRecording}
          title={isRecording ? 'Stop listening' : 'Speak command'}
        >
          <span>🎤</span>
        </button>
        <button
          type="button"
          className={`mode-toggle ${taskMode ? 'work' : 'chat'}`}
          onClick={() => setTaskMode(t => !t)}
          title="Switch between Chat and Worker Task Mode"
        >
          {taskMode ? 'WORK' : 'CHAT'}
        </button>
        <form className="input-wrapper" onSubmit={handleSend}>
          <input
            type="text"
            placeholder={
              taskMode
                ? 'ASSIGN WORKER TASK TO JARVIS...'
                : 'COMMAND JARVIS OR SAY "HEY DUDE"...'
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
              Connect your phone to the same Wi-Fi and open:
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
            <button
              type="button"
              className="quick-btn red-btn active"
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
