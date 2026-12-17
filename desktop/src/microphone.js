const MICROPHONE = 'microphone';
const MEDIA_PERMISSION = 'media';
const NOT_DETERMINED = 'not-determined';
const GRANTED = 'granted';

async function ensureMicrophoneAccess({ platform, systemPreferences }) {
  if (platform !== 'darwin') return true;
  try {
    const status = systemPreferences.getMediaAccessStatus(MICROPHONE);
    if (status === GRANTED) return true;
    if (status !== NOT_DETERMINED) return false;
    return await systemPreferences.askForMediaAccess(MICROPHONE);
  } catch (error) {
    console.error(`Could not check or ask for microphone access: ${error.message}`);
    return false;
  }
}

async function resolvePermission({ allowed, permission, platform, systemPreferences }) {
  if (!allowed) return false;
  if (permission !== MEDIA_PERMISSION) return true;
  return ensureMicrophoneAccess({ platform, systemPreferences });
}

module.exports = { ensureMicrophoneAccess, resolvePermission };
