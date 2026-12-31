const labels = { rename: '保存新用户名', password: '更新密码', delete: '永久注销账号' }

export function setupAccount(api, session, clearSession, keySlot) {
  const dialog = document.querySelector('#account')
  const form = dialog.querySelector('form')
  const settings = document.querySelector('#settings')
  const mobileSettings = document.querySelector('#mobile-settings')
  const title = dialog.querySelector('#account-title')
  const close = dialog.querySelector('#close-account')
  const save = dialog.querySelector('#save')
  const error = dialog.querySelector('#account-error')
  const buttons = dialog.querySelectorAll('button')
  const modes = dialog.querySelectorAll('button[data-mode]')

  function select(mode) {
    form.reset()
    error.textContent = ''
    dialog.dataset.mode = mode
    const menu = mode === 'menu'
    const mobile = dialog.hasAttribute('data-mobile')
    title.textContent = mobile && !menu ? form.querySelector('[data-mode=' + mode + ']').textContent : '账号设置'
    close.textContent = menu ? '关闭' : '返回'
    dialog.querySelector('#account-fields').hidden = menu
    form.elements.current_password.disabled = menu
    save.textContent = labels[mode] ?? ''
    for (const button of modes) button.setAttribute('aria-pressed', button.dataset.mode === mode)
    for (const label of form.querySelectorAll('[data-for]')) {
      label.hidden = label.dataset.for !== mode
      label.querySelector('input').disabled = label.hidden
    }
    dialog.querySelector('#account-hint').textContent = mode === 'delete'
      ? '将永久删除「' + session.username + '」及其在服务器上收发的全部消息和附件，所有设备都会退出。已下载的副本不受影响。'
      : '当前账号：' + session.username + '。保存后其他设备需要重新登录。'
  }
  settings.disabled = false
  mobileSettings.disabled = false
  settings.onclick = mobileSettings.onclick = event => {
    const mobile = event.currentTarget === mobileSettings
    dialog.toggleAttribute('data-mobile', mobile)
    dialog.querySelector('#logout-error').textContent = ''
    dialog.querySelector('#account-name').textContent = session.username
    select(mobile ? 'menu' : 'rename')
    dialog.showModal()
  }
  for (const button of modes) button.onclick = () => select(button.dataset.mode)
  function back() {
    if (dialog.hasAttribute('data-mobile') && dialog.dataset.mode !== 'menu') select('menu')
    else dialog.close()
  }
  close.onclick = dialog.querySelector('#cancel').onclick = back
  dialog.oncancel = event => {
    event.preventDefault()
    if (!save.disabled) back()
  }
  const logout = document.querySelector('#logout')
  logout.onclick = dialog.querySelector('#mobile-logout').onclick = async () => {
    const feedback = dialog.open ? dialog.querySelector('#logout-error') : document.querySelector('#status')
    feedback.textContent = ''
    logout.disabled = true
    for (const button of buttons) button.disabled = true
    try {
      await api('logout', {})
      clearSession()
    } catch (e) {
      feedback.textContent = e.message
    } finally {
      logout.disabled = false
      for (const button of buttons) button.disabled = false
    }
  }
  dialog.onclose = () => form.reset()
  form.onsubmit = async event => {
    event.preventDefault()
    const mode = dialog.dataset.mode
    if (mode === 'menu' || save.disabled) return
    const body = Object.fromEntries(new FormData(form))
    if (mode === 'password' && body.new_password !== body.repeat_password) {
      error.textContent = '两次输入的新密码不一致'
      return
    }
    delete body.repeat_password
    if (mode === 'delete') body.confirm = form.elements.confirm.checked
    if (mode === 'rename') body.new_username = body.new_username.trim()
    error.textContent = ''
    for (const button of buttons) button.disabled = true
    try {
      const result = await api('account/' + mode, body)
      if (mode === 'delete') {
        localStorage.removeItem('yinhe.key.' + keySlot)
        clearSession()
        return
      }
      if (mode === 'rename') {
        session.username = result.username
        document.querySelector('#me').textContent = result.username
        if (JSON.parse(localStorage.getItem('yinhe.session'))?.token === session.token)
          localStorage.setItem('yinhe.session', JSON.stringify(session))
      }
      dialog.close()
      document.querySelector('#status').textContent = mode === 'rename' ? '用户名已更新' : '密码已更新'
    } catch (e) {
      error.textContent = e.message
    } finally {
      for (const button of buttons) button.disabled = false
    }
  }
}
