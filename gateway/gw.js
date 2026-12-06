// Gateway de APIs (console-n2): hash SHA-256 da X-Api-Key para o modo degradado.
// Usado so quando o controlador nao responde; o nginx compara o hash com o mapa local.
import crypto from 'crypto';

function hash_chave(r) {
    const k = r.headersIn['X-Api-Key'];
    if (!k || k.length > 100) {
        return '';
    }
    return crypto.createHash('sha256').update(k).digest('hex');
}

export default { hash_chave };
