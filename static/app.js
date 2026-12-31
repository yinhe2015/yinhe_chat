import { setupAccount } from './account.js'
import { identity, base64, decode, encrypt, decrypt, fileKey, exportKey } from './crypto.js'

const $ = s => document.querySelector(s)
const status = text => { $('#status').textContent = text }
const session = JSON.parse(localStorage.getItem('yinhe.session'))
const login = $('#login')
const redirect = () => location.replace('/')

async function api(path, body, binary = false) {
  const headers = {}
  if (session) headers.Authorization = 'Bearer ' + session.token
  if (body && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(body)
  }
  const response = await fetch('/api/' + path, { method: body ? 'POST' : 'GET', headers, body })
  if (response.ok && binary) return new Uint8Array(await response.arrayBuffer())
  const data = await response.json()
  if (!response.ok) {
    if (response.status === 401 && !login) clearSession()
    throw Object.assign(new Error(data.error), { status: response.status })
  }
  return data
}

function clearSession() {
  if (JSON.parse(localStorage.getItem('yinhe.session'))?.token === session.token)
    localStorage.removeItem('yinhe.session')
  redirect()
}

window.addEventListener('storage', e => {
  if (e.key === 'yinhe.session' || e.key === null) location.reload()
})

if (login) {
  $('#http-warning').hidden = location.protocol !== 'http:'
  if (session) location.replace('/chat.html')
  login.onsubmit = async event => {
    event.preventDefault()
    const credentials = Object.fromEntries(new FormData(login))
    credentials.username = credentials.username.trim()
    const register = event.submitter === $('#register')
    login.querySelectorAll('button').forEach(b => b.disabled = true)
    try {
      status('')
      if (register) await api('register', credentials)
      const { token } = await api('login', credentials)
      localStorage.setItem('yinhe.session', JSON.stringify({ username: credentials.username, token }))
      location.replace('/chat.html')
    } catch (e) {
      status(e.message)
      login.querySelectorAll('button').forEach(b => b.disabled = false)
    }
  }
} else if (!session) redirect()
else start().catch(e => status('初始化失败，请刷新重试。' + e.message))

async function start() {
  const { user_id, username, legacy_username } = await api('account')
  session.username = username
  $('#me').textContent = username
  $('#logout').onclick = async () => {
    try {
      await api('logout', {})
      clearSession()
    } catch (e) { status(e.message) }
  }
  const keySlot = legacy_username ?? '\0uid:' + user_id
  setupAccount(api, session, clearSession, keySlot)
  const keys = await identity(keySlot)
  await api('devices', { public_key: JSON.stringify(keys.publicKey) })
  async function recipients(name) {
    const { devices } = await api('devices/' + encodeURIComponent(name))
    return Promise.all(devices.map(async d => ({
      device_id: d.id, key: await keys.derive(JSON.parse(d.public_key))
    })))
  }

  const histories = new Map()
  const contacts = new Map()
  const thread = $('#thread')
  const input = $('textarea')
  let active
  function select(id) {
    if (active === id || (active && $('fieldset').disabled)) return
    contacts.get(active)?.classList.remove('active')
    active = id
    const button = contacts.get(id)
    button.classList.add('active')
    button.classList.remove('unread')
    $('#peer').textContent = button.textContent
    $('fieldset').disabled = false
    input.value = ''
    thread.replaceChildren(...histories.get(id))
    thread.scrollTop = thread.scrollHeight
    status('')
  }
  function addContact(id, username) {
    if (id === user_id) return
    if (!contacts.has(id)) {
      const button = document.createElement('button')
      button.onclick = () => select(id)
      contacts.set(id, button)
      histories.set(id, [])
      $('#users').append(button)
    }
    const button = contacts.get(id)
    if (button.textContent !== username) {
      button.textContent = username
      if (active === id) $('#peer').textContent = username
    }
  }
  function syncContacts(accounts) {
    const ids = new Set(accounts.map(a => a.id))
    for (const [id, button] of contacts) {
      if (ids.has(id)) continue
      button.remove()
      contacts.delete(id)
      histories.delete(id)
      if (id === active) {
        active = null
        input.value = ''
        thread.replaceChildren()
        $('fieldset').disabled = true
      }
    }
    for (const a of accounts) addContact(a.id, a.username)
  }
  function show(id, content, mine, timestamp = Date.now()) {
    if (!contacts.has(id)) return
    const bubble = document.createElement('article')
    if (mine) bubble.className = 'mine'
    if (content.type === 'file') {
      const link = document.createElement('button')
      link.textContent = '↓ ' + content.filename
      link.onclick = async () => {
        link.disabled = true
        try { await download(content) }
        catch { status('下载或解密失败，请重试') }
        finally { link.disabled = false }
      }
      bubble.append(link)
    } else bubble.textContent = content.text
    const time = document.createElement('time')
    time.textContent = new Date(timestamp).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    bubble.append(time)
    histories.get(id).push(bubble)
    if (active === id) {
      thread.append(bubble)
      thread.scrollTop = thread.scrollHeight
    } else contacts.get(id).classList.add('unread')
  }
  async function poll() {
    try {
      const { accounts } = await api('users')
      syncContacts(accounts)
      const { messages } = await api('messages/pending')
      for (const msg of messages) addContact(msg.sender_id, msg.sender)
      if (!active && contacts.size) select(messages[0]?.sender_id || contacts.keys().next().value)
      if (!active) $('#peer').textContent = '等待其他用户注册'
      const batch = new Map()
      for (const msg of messages) {
        try {
          if (!batch.has(msg.sender_key))
            batch.set(msg.sender_key, await keys.derive(JSON.parse(msg.sender_key)))
          const plain = await decrypt(batch.get(msg.sender_key), decode(msg.ciphertext), msg.iv)
          const content = JSON.parse(new TextDecoder().decode(plain))
          if (content.type === 'file') {
            if (!Number.isSafeInteger(content.file_id) || typeof content.filename !== 'string') throw Error()
          } else if (typeof content.text !== 'string') throw Error()
          show(msg.sender_id, content, false, msg.created_at * 1000)
        } catch {
          show(msg.sender_id, { text: '消息无法解密，请核对登录设备。' }, false, msg.created_at * 1000)
        }
      }
      if ($('#status').textContent === '连接中断，正在重试…') status('')
    } catch { status('连接中断，正在重试…') }
    finally { setTimeout(poll, 3000) }
  }
  poll()

  async function send(file) {
    const receiverId = active
    const receiver = contacts.get(receiverId)?.textContent
    const text = input.value.trim()
    if (!receiver || (!file && !text)) return
    $('fieldset').disabled = true
    status(file ? '正在加密并上传…' : '')
    try {
      let targets = await recipients(receiver)
      const content = file ? await upload(file, receiver, receiverId) : { type: 'text', text }
      const raw = new TextEncoder().encode(JSON.stringify(content))
      for (let attempt = 0; ; attempt++) {
        const copies = await Promise.all(targets.map(async ({ device_id, key }) => {
          const { bytes, iv } = await encrypt(key, raw)
          return { device_id, ciphertext: base64(bytes), iv }
        }))
        try {
          await api('messages', { receiver, receiver_id: receiverId, copies })
          break
        } catch (e) {
          if (attempt || e.status !== 409) throw e
          targets = await recipients(receiver)
        }
      }
      show(receiverId, content, true)
      if (!file && active === receiverId) input.value = ''
      status('')
    } catch (e) { status('发送失败。' + e.message) }
    finally {
      $('fieldset').disabled = !active
      if (!file) input.focus()
    }
  }
  $('#compose').onsubmit = e => { e.preventDefault(); send() }
  input.onkeydown = e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault()
      send()
    }
  }
  $('#attach').onclick = () => $('#file').click()
  $('#file').onchange = e => {
    const file = e.target.files[0]
    e.target.value = ''
    if (file) send(file)
  }
}

async function upload(file, receiver, receiverId) {
  if (file.size >= 20 * 1024 ** 2) throw Error('请选择小于 20 MiB 的文件')
  const key = await fileKey()
  const { bytes, iv } = await encrypt(key, new Uint8Array(await file.arrayBuffer()))
  const body = new FormData()
  body.append('file', new Blob([bytes]), 'encrypted.bin')
  body.append('receiver', receiver)
  body.append('receiver_id', receiverId)
  body.append('filename', file.name)
  const { file_id } = await api('files', body)
  return { type: 'file', file_id, filename: file.name, key: await exportKey(key), iv }
}

async function download(content) {
  const bytes = await api('files/' + content.file_id, null, true)
  const plain = await decrypt(await fileKey(decode(content.key)), bytes, content.iv)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([plain]))
  link.download = content.filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 60000)
}
