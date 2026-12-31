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
  const keySlot = legacy_username ?? '\0uid:' + user_id
  setupAccount(api, session, clearSession, keySlot)
  const keys = await identity(keySlot)
  await api('devices', { public_key: JSON.stringify(keys.publicKey) })
  async function recipients(name) {
    const { devices, sync_devices } = await api('devices/' + encodeURIComponent(name))
    return Promise.all([...devices, ...sync_devices].map(async d => ({
      device_id: d.id, key: await keys.derive(JSON.parse(d.public_key))
    })))
  }

  const histories = new Map()
  const contacts = new Map()
  const thread = $('#thread')
  const input = $('textarea')
  const picker = $('#chats')
  function choose(id) {
    if (picker.open) picker.close()
    select(id)
  }
  const spaces = new Map()
  for (const id of ['assistant', 'shared']) {
    const button = $('#' + id)
    contacts.set(id, button)
    histories.set(id, [])
    spaces.set(id, { cursor: 0, key: null, loading: null })
    button.onclick = () => choose(id)
  }
  const sidebar = $('aside')
  const switchChat = $('#switch-chat')
  switchChat.disabled = false
  switchChat.onclick = () => {
    picker.append(sidebar)
    picker.showModal()
    sidebar.querySelector('.active')?.focus()
  }
  $('#close-chats').onclick = () => picker.close()
  picker.onclose = () => $('.shell').insertBefore(sidebar, $('.room'))
  // Return the same sidebar to the grid when rotating with the picker open.
  new ResizeObserver(() => {
    if (picker.open && !switchChat.getClientRects().length) picker.close()
  }).observe(switchChat)

  let active
  function select(id) {
    if (active === id || (active && $('fieldset').disabled)) return
    contacts.get(active)?.classList.remove('active')
    active = id
    const button = contacts.get(id)
    button.classList.add('active')
    button.classList.remove('unread')
    $('#peer').textContent = button.textContent
    $('#audience').textContent = id === 'shared' ? '所有登录用户可见' :
      id === 'assistant' ? '仅自己可见' : '端到端加密'
    $('#audience').classList.toggle('public', id === 'shared')
    input.placeholder = id === 'shared' ? '发送给所有登录用户…' :
      id === 'assistant' ? '发送到自己的设备…' : '输入消息…'
    $('fieldset').disabled = false
    input.value = ''
    const fragment = document.createDocumentFragment()
    for (const bubble of histories.get(id)) fragment.append(bubble)
    thread.replaceChildren(fragment)
    thread.scrollTop = thread.scrollHeight
    status('')
    if (spaces.has(id)) refreshSpace(id).catch(e => status('读取会话失败。' + e.message))
  }
  function addContact(id, username) {
    if (id === user_id) return
    if (!contacts.has(id)) {
      const button = document.createElement('button')
      button.onclick = () => choose(id)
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
  let previousAccounts
  function syncContacts(accounts) {
    const snapshot = JSON.stringify(accounts)
    if (snapshot === previousAccounts) return
    previousAccounts = snapshot
    const names = new Map(accounts.map(a => [a.id, a.username]))
    // Shared posts follow renames and disappear when the sender deletes their account.
    for (const bubble of histories.get('shared')) {
      const name = names.get(Number(bubble.dataset.author))
      if (!name) bubble.remove()
      else if (bubble.firstChild.textContent !== name) bubble.firstChild.textContent = name
    }
    histories.set('shared', histories.get('shared').filter(b => names.has(Number(b.dataset.author))))
    for (const [id, button] of contacts) {
      if (spaces.has(id) || names.has(id)) continue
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
  function show(id, content, mine, timestamp = Date.now(), author = null) {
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
    if (author) {
      const label = document.createElement('strong')
      label.className = 'author'
      bubble.dataset.author = author.sender_id
      label.textContent = author.sender
      bubble.prepend(label)
    }
    const time = document.createElement('time')
    time.textContent = new Date(timestamp).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    bubble.append(time)
    histories.get(id).push(bubble)
    if (active === id) {
      thread.append(bubble)
      thread.scrollTop = thread.scrollHeight
    } else contacts.get(id).classList.add('unread')
  }
  async function openContent(msg, key) {
    const plain = await decrypt(key, decode(msg.ciphertext), msg.iv)
    const content = JSON.parse(new TextDecoder().decode(plain))
    if (content.type === 'file') {
      if (!Number.isSafeInteger(content.file_id) || typeof content.filename !== 'string') throw Error()
    } else if (content.type !== 'text' || typeof content.text !== 'string') throw Error()
    return content
  }
  async function readSpace(id, state) {
    do {
      const page = await api('spaces/' + id + '?after=' + state.cursor)
      state.key ??= await fileKey(decode(page.key))
      for (const msg of page.messages) {
        let content
        try { content = await openContent(msg, state.key) }
        catch { content = { type: 'text', text: '消息无法解密' } }
        show(id, content, msg.sender_id === user_id, msg.created_at * 1000,
          id === 'shared' ? msg : null)
        state.cursor = msg.id
      }
      if (!page.more) break
    } while (active === id)
  }
  function refreshSpace(id) {
    const state = spaces.get(id)
    state.loading ??= readSpace(id, state).finally(() => { state.loading = null })
    return state.loading
  }
  async function poll() {
    try {
      const { accounts, latest } = await api('users')
      syncContacts(accounts)
      const { messages } = await api('messages/pending?include_sent=1')
      for (const msg of messages) addContact(msg.peer_id ?? msg.sender_id, msg.peer ?? msg.sender)
      if (!active) select(messages[0]?.peer_id ?? messages[0]?.sender_id ??
        accounts.find(a => a.id !== user_id)?.id ?? 'assistant')
      for (const [id, state] of spaces) {
        if (latest[id] <= state.cursor) continue
        if (id === active) refreshSpace(id).catch(e => status('读取会话失败。' + e.message))
        else contacts.get(id).classList.add('unread')
      }
      const batch = new Map()
      for (const msg of messages) {
        try {
          if (!batch.has(msg.sender_key))
            batch.set(msg.sender_key, await keys.derive(JSON.parse(msg.sender_key)))
          const content = await openContent(msg, batch.get(msg.sender_key))
          show(msg.peer_id ?? msg.sender_id, content, msg.peer_id != null, msg.created_at * 1000)
        } catch {
          show(msg.peer_id ?? msg.sender_id, { text: '消息无法解密，请核对登录设备。' },
            msg.peer_id != null, msg.created_at * 1000)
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
    switchChat.disabled = true
    status(file ? '正在加密并上传…' : '')
    try {
      if (spaces.has(receiverId)) {
        await refreshSpace(receiverId)
        const content = file ? await upload(file, null, receiverId) : { type: 'text', text }
        const raw = new TextEncoder().encode(JSON.stringify(content))
        const { bytes, iv } = await encrypt(spaces.get(receiverId).key, raw)
        await api('spaces/' + receiverId, { ciphertext: base64(bytes), iv })
        // Read from the cursor so concurrent posts stay ordered and appear once.
        if (spaces.get(receiverId).loading) await spaces.get(receiverId).loading
        await refreshSpace(receiverId)
      } else {
        let targets = await recipients(receiver)
        const content = file ? await upload(file, receiver, receiverId) : { type: 'text', text }
        const raw = new TextEncoder().encode(JSON.stringify(content))
        for (let attempt = 0; ; attempt++) {
          const copies = await Promise.all(targets.map(async ({ device_id, key }) => {
            const { bytes, iv } = await encrypt(key, raw)
            return { device_id, ciphertext: base64(bytes), iv }
          }))
          try {
            await api('messages', { receiver, receiver_id: receiverId, copies, sync: true })
            break
          } catch (e) {
            if (attempt || e.status !== 409) throw e
            targets = await recipients(receiver)
          }
        }
        show(receiverId, content, true)
      }
      if (!file && active === receiverId) input.value = ''
      status('')
    } catch (e) { status('发送失败。' + e.message) }
    finally {
      switchChat.disabled = false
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
  if (receiver === null) body.append('space', receiverId)
  else {
    body.append('receiver', receiver)
    body.append('receiver_id', receiverId)
  }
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
