// Receive only the signature inputs from Synapse's private stdin pipe.
const {createPublicKey, verify} = require('node:crypto');
const [jwk, body, signature] = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const key = createPublicKey({key: jwk, format: 'jwk'});
if (key.asymmetricKeyType === 'rsa' && key.asymmetricKeyDetails.modulusLength >= 2048 &&
    verify('RSA-SHA256', Buffer.from(body, 'ascii'), key, Buffer.from(signature, 'base64url'))) {
    process.stdout.write('valid');
} else {
    process.exitCode = 1;
}
