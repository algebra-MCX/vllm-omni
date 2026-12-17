// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
'use strict'
const el = id => document.getElementById(id)
const show = (id, value) => { el(id).textContent = value }
const ws = new WebSocket("ws://" + location.host + "/ws")
const open = () => ws.readyState === WebSocket.OPEN
const send = data => { if (open()) ws.send(JSON.stringify(data)) }
let armed = false, starting = false, hardware = 0, threshold = 500, minimum = 0
let audio, stream, recorder, playerEnd = 0, useTTS = false, pending = null
let quiet = 30, active = false, pendingAudio = 0, generation = 0
const sources = new Set()
const acks = new Map()
const metrics = ["asr","route","action","effect","reply","audio","hold"]
const clock = () => performance.now()
const records = []
let record = {}, start = 0, onset = 0, frames = 0, energy = 0

function log(label, body, kind = "") {
  const item = document.createElement("div")
  item.className = "entry " + kind
  const title = document.createElement("b")
  title.textContent = label
  const at = document.createElement("time")
  at.textContent = new Date().toLocaleTimeString([], {hour12:false})
  title.append(at)
  item.append(title,document.createTextNode(body))
  const history = el("history")
  history.append(item)
  if (history.children.length > 80) history.firstChild.remove()
  history.scrollTop = history.scrollHeight
}

function measure(name, value = clock()-start) {
  if (!start || !metrics.includes(name) || !(value >= 0) || !Number.isFinite(value)) return
  if (["action","effect","reply","audio","hold"].includes(name) && name in record) return
  record[name] = Math.round(value*10)/10
  show(name, Math.round(value)+" ms")
}

function begin(origin) {
  onset = start = clock()
  record = {origin}
  records.push(record)
  if (records.length > 50) records.shift()
  metrics.forEach(name=>show(name,"—"))
  quiet = 0
  active = origin === "speech"
  minimum = generation+1
  silence()
  record.local_cut_ms = Math.round((clock()-onset)*10)/10
}

el("save").onclick = () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify({unit:"ms",records},null,2)],{type:"application/json"}))
  const a = document.createElement("a")
  a.href = url
  a.download = "vlive-timings.json"
  a.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}

function progress() {
  if (!audio) return
  for (const [id,track] of acks) {
    let rendered = 0
    for (const [at,duration] of track.parts) rendered += Math.min(duration,Math.max(0,audio.currentTime-at))
    const ms = Math.floor(rendered*1000+1e-6)
    if (ms > track.reported) {
      send({type:"played", response_id:id, ms})
      track.reported = ms
    }
    if (audio.currentTime >= track.end) {
      track.played = rendered
      track.parts = [[audio.currentTime-rendered,rendered]]
    }
  }
}
setInterval(progress,120)

function silence() {
  progress()
  acks.clear()
  for (const source of sources) {
    source.onended = null
    source.stop()
  }
  sources.clear()
  window.speechSynthesis?.cancel()
  frames = energy = playerEnd = pendingAudio = 0
}

function play(e) {
  if (!audio || !armed || !el("read").checked || e.generation < minimum) return
  if (e.type === "front_audio" && (active || pending || pendingAudio)) return
  if (e.type === "speech" && !pendingAudio) silence()
  const input = Uint8Array.from(atob(e.pcm), c=>c.charCodeAt(0))
  const samples = new Int16Array(input.buffer)
  if (!samples.length) return
  const data = audio.createBuffer(1,samples.length,24000)
  const output = data.getChannelData(0)
  const source = audio.createBufferSource()
  const now = audio.currentTime
  const at = Math.max(now,playerEnd)
  if (e.type === "speech") pendingAudio++
  for (let i=0;i<samples.length;i++) {
    output[i] = samples[i]/32768
    energy += samples[i]*samples[i]
    if (++frames===480) {
      if (energy >= 480*500*500) {
        const offset = Math.max(0,at-now+(i-479)/24000)
        measure("audio", clock()-start+1000*offset)
      }
      frames = energy = 0
    }
  }
  playerEnd = at+data.duration
  if (e.response_id) {
    const id = e.response_id
    if (!acks.has(id)) acks.set(id,{parts:[], reported:0})
    const track=acks.get(id)
    track.parts.push([at,data.duration])
    track.end=playerEnd
    if (acks.size>20) acks.delete(acks.keys().next().value)
  }
  source.buffer = data
  source.connect(audio.destination)
  source.onended = () => {
    sources.delete(source)
    if (e.type==="speech") pendingAudio--
    progress()
  }
  sources.add(source)
  source.start(at)
}

function speakFallback(message) {
  if (useTTS || !armed || !el("read").checked || !window.speechSynthesis || !message) return
  silence()
  const voice = new SpeechSynthesisUtterance(message)
  voice.lang=/[\u4e00-\u9fff]/.test(message)?"zh-CN":"en-US"
  window.speechSynthesis.speak(voice)
}

function reflect() {
  for (const id of ["mic","keyboard","share"]) el(id).disabled = !open() || armed || starting
  el("stop").disabled = !open() || !(armed || starting)
  el("input").disabled = el("send").disabled = !armed
}

function closeLocally() {
  armed = starting = active = false
  hardware++
  if (recorder) {
    recorder.port.onmessage = null
    recorder.disconnect()
  }
  stream?.getTracks().forEach(track=>track.stop())
  stream = recorder = null
  pending = null
  quiet = 30
  silence()
  el("confirm").hidden = el("view").hidden = true
  el("screen").removeAttribute("src")
  reflect()
}

function stop() {
  if (!armed && !starting) return
  closeLocally()
  send({type:"stop"})
  show("status","已在本机停播")
  show("task","停止控制")
}

function onFrame({data}) {
  if (!armed || !open()) return
  if (ws.bufferedAmount>12800) {
    stop()
    log("已停止","本地音频堆积，请检查电脑负载。","warn")
    return
  }
  let sum=0
  for (const x of new Int16Array(data)) sum+=x*x
  if (sum>=320*threshold*threshold) {
    if (!active) begin("speech")
    else if (quiet>=13) {
      silence()
      for (const key of ["asr","route"]) {
        delete record[key]
        show(key,"—")
      }
    }
    start = clock()
    quiet = 0
  } else if (++quiet>=30) active = false
  ws.send(data)
}

async function arm(mic) {
  if (armed || starting || !open()) return
  starting = true
  reflect()
  const token = ++hardware
  try {
    audio = audio || new AudioContext()
    await audio.resume()
    if (mic) {
      if (!audio.captureReady) {
        await audio.audioWorklet.addModule("/pcm_worklet.js")
        audio.captureReady = true
      }
      if (audio.sampleRate<16000) throw Error("采样率过低")
      const input = await navigator.mediaDevices.getUserMedia({
        audio:{channelCount:1, echoCancellation:true, noiseSuppression:true}
      })
      if (token!==hardware || !open()) {
        input.getTracks().forEach(track=>track.stop())
        return
      }
      stream = input
      const node = recorder = new AudioWorkletNode(audio, "fullduplex-pcm-capture", {
        numberOfOutputs: 0,
        processorOptions: { targetRate: 16000, frameSamples: 320 }
      })
      input.getAudioTracks()[0].onended=stop
      node.port.onmessage=event=>{ if(node===recorder) onFrame(event) }
      audio.createMediaStreamSource(input).connect(node)
    }
    if(token===hardware) send({type:"arm",audio:mic,preview:el("preview").checked,share:el("share").checked})
  } catch (error) {
    closeLocally()
    log("启动失败",error.message,"warn")
  }
}

function mark([x,y]) {
  const canvas=el("overlay")
  const ctx=canvas.getContext("2d")
  ctx.clearRect(0,0,canvas.width,canvas.height)
  ctx.beginPath()
  ctx.arc(x,y,16,0,2*Math.PI)
  ctx.strokeStyle="#ff6751"
  ctx.lineWidth=5
  ctx.stroke()
  clearTimeout(mark.timeout)
  mark.timeout=setTimeout(()=>ctx.clearRect(0,0,canvas.width,canvas.height),1300)
}
el("screen").onload=()=>{
  const image=el("screen"), canvas=el("overlay")
  if(canvas.width!==image.naturalWidth || canvas.height!==image.naturalHeight) {
    canvas.width=image.naturalWidth
    canvas.height=image.naturalHeight
  }
}

const actionNames = {open_app:"打开应用",type_text:"听写",type:"输入",key:"快捷键",press_key:"快捷键",
    click:"点击",double_click:"双击",enter:"回车",wait:"等待画面",scroll:"滚动"}
const effectNames = {app_activated:"已切到前台",text_inserted:"已核对文本",toggle_changed:"控件状态已改变"}
const describe = a => [actionNames[a.action]||a.action, a.target||a.element||a.text||a.key||a.name||a.dy].filter(Boolean).join(" · ")

ws.onmessage = ({data})=>{
  const e=JSON.parse(data)
  if (e.generation<generation) return
  generation=e.generation
  if(e.type==="ready") {
    threshold=e.rms
    useTTS=e.tts
    el("frontOption").hidden=!e.front
    show("services",[e.front?"实时对话可用":"语音指令",e.tts?"vLLM-Omni 语音合成":"系统朗读"].join(" · "))
    show("status","已连接，尚未控制")
    reflect()
  } else if(e.type==="armed" && starting) {
    starting=false
    armed=true
    show("status",e.audio?"正在听":"已启用文字控制")
    show("task",e.audio?"请说出任务，按 Esc 接管":"请输入任务")
    reflect()
  } else if(e.type==="disarmed") {
    closeLocally()
    show("status","控制已停止")
    show("task","等待指令")
  } else if(e.type==="error") {
    log("执行失败",e.message,"warn")
  } else if(!armed) return
  else if(e.type==="frame" && el("preview").checked) {
    el("screen").src="data:image/jpeg;base64,"+e.jpeg
    show("title",e.title)
    el("view").hidden=false
  } else if(e.type==="hidden") {
    el("view").hidden=true
    el("screen").removeAttribute("src")
  } else if(e.type==="speech_started") {
    measure("hold",clock()-onset)
    show("task","正在听，已暂停后续操作")
  } else if(e.type==="measurement") measure(e.name,e.ms)
  else if(e.type==="user_text") {
    show("task",e.text)
    log(e.partial?"识别候选":"指令",e.text,"said")
  } else if(e.type==="ignored") show("task","没有新的电脑指令")
  else if(e.type==="task") show("task",e.text)
  else if(e.type==="dictation") show("task",e.on?"正在听写，说“结束听写”退出":"听写结束")
  else if(e.type==="action") {
    if (e.action.action!=="wait") measure("action")
    if (e.effect) measure("effect")
    if (e.px) mark(e.px)
    log(effectNames[e.effect]||"动作已返回",describe(e.action))
    pending=null
    el("confirm").hidden=true
  } else if(e.type==="confirm_request") {
    pending=e.id
    show("target",describe(e.action))
    el("confirm").hidden=false
    speakFallback("请核对 "+describe(e.action)+"，等待你的决定。")
  } else if(e.type==="declined") {
    el("confirm").hidden=true
    pending=null
    log("已取消","未确认或已过期。","warn")
  } else if(e.type==="speech"||e.type==="front_audio") play(e)
  else if(e.type==="front_text") {
    if (!active && !pending) show("task",e.text)
  } else if(e.type==="front_ready") show("status","实时对话已连接")
  else if(e.type==="front_offline") show("status","实时语音断开，指令仍可用")
  else if(e.type==="done") {
    measure("reply")
    log("视觉模型回复",e.answer,"answer")
    show("task",e.answer||"任务已结束")
    speakFallback(e.answer)
  } else if(e.type==="stopped") {
    el("confirm").hidden=true
    pending=null
    silence()
    if(e.reason!=="superseded") {
      log("已停止",e.reason)
      show("task","等待新指令")
    }
  } else if(["audio_error","limit","blocked"].includes(e.type)) {
    log("需要检查",e.message,"warn")
    el("confirm").hidden=true
  }
}

el("mic").onclick=()=>arm(true)
el("keyboard").onclick=()=>arm(false)
el("stop").onclick=stop
el("decline").onclick=()=>send({type:"decline",id:pending})
el("preview").onchange=()=>{
  if(armed) send({type:"preview",on:el("preview").checked})
  if(!el("preview").checked) {
    el("view").hidden=true
    el("screen").removeAttribute("src")
  }
}
el("read").onchange=()=>{if(!el("read").checked) silence()}
el("prompt").onsubmit=ev=>{
  ev.preventDefault()
  const value=el("input").value.trim()
  if (!value || !armed) return
  begin("keyboard")
  send({type:"text",text:value})
  el("input").value=""
}
ws.onclose=()=>{
  closeLocally()
  show("status","已断开")
  log("已停止","确认只有一个控制台处于连接状态，再重新打开。","warn")
}
window.addEventListener("keydown",e=>{if(e.key==="Escape")stop()})
window.addEventListener("pagehide",()=>{stop();ws.close()})
