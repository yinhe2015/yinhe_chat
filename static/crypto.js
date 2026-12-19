// Both implementations use the 32-byte ECDH x coordinate and append a 16-byte GCM tag.
const subtle = crypto.subtle
const fallback = subtle ? null : await import('./noble.js')
const curve = { name: 'ECDH', namedCurve: 'P-256' }
const aes = { name: 'AES-GCM', length: 256 }
const random = n => crypto.getRandomValues(new Uint8Array(n))
export const base64 = bytes => btoa(Array.from(bytes, b => String.fromCharCode(b)).join(''))
const url64 = bytes => base64(bytes).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
export const decode = s => Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0))

async function generate() {
  if (subtle) {
    const pair = await subtle.generateKey(curve, true, ['deriveKey'])
    return subtle.exportKey('jwk', pair.privateKey)
  }
  const d = fallback.p256.utils.randomSecretKey()
  const point = fallback.p256.getPublicKey(d, false)
  return { kty: 'EC', crv: 'P-256', d: url64(d), x: url64(point.slice(1, 33)), y: url64(point.slice(33)) }
}

export async function identity(username) {
  const slot = 'yinhe.key.' + username
  const jwk = JSON.parse(localStorage.getItem(slot)) || await generate()
  const { kty, crv, x, y } = jwk
  const secret = subtle ? await subtle.importKey('jwk', jwk, curve, false, ['deriveKey']) : decode(jwk.d)
  localStorage.setItem(slot, JSON.stringify(jwk))
  return {
    publicKey: { kty, crv, x, y },
    async derive(peer) {
      if (subtle) {
        const key = await subtle.importKey('jwk', peer, curve, false, [])
        return subtle.deriveKey({ name: 'ECDH', public: key }, secret, aes, false, ['encrypt', 'decrypt'])
      }
      const point = Uint8Array.of(4, ...decode(peer.x), ...decode(peer.y))
      return fallback.p256.getSharedSecret(secret, point, false).slice(1, 33)
    }
  }
}

export function fileKey(raw = random(32)) {
  return subtle ? subtle.importKey('raw', raw, aes, true, ['encrypt', 'decrypt']) : raw
}

export async function exportKey(key) {
  return base64(subtle ? new Uint8Array(await subtle.exportKey('raw', key)) : key)
}

export async function encrypt(key, data) {
  const iv = random(12)
  const bytes = subtle ? new Uint8Array(await subtle.encrypt({ name: aes.name, iv }, key, data))
    : fallback.gcm(key, iv).encrypt(data)
  return { bytes, iv: base64(iv) }
}

export async function decrypt(key, bytes, encodedIV) {
  const iv = decode(encodedIV)
  return subtle ? new Uint8Array(await subtle.decrypt({ name: aes.name, iv }, key, bytes))
    : fallback.gcm(key, iv).decrypt(bytes)
}
