"""Independent speech-to-text adapter. Receives audio only, never EHR context."""
import json
import urllib.error
import urllib.request
import uuid
from .fhir_access import NoRedirect

MAX_AUDIO_BYTES = 8 * 1024 * 1024
AUDIO_TYPES = {'audio/webm': 'webm', 'audio/mp4': 'mp4', 'audio/ogg': 'ogg', 'audio/wav': 'wav'}

class SpeechError(RuntimeError):
    pass

def transcribe(audio, content_type, api_key, opener=None):
    mime = content_type.split(';')[0].strip().lower()
    if mime not in AUDIO_TYPES or not 0 < len(audio) <= MAX_AUDIO_BYTES:
        raise ValueError('Record a supported audio clip under 8 MB')
    if not api_key:
        raise ValueError('Connect your OpenAI key before recording')
    boundary = 'speech-' + uuid.uuid4().hex
    parts = []
    for name, value in [('model', 'gpt-4o-mini-transcribe'), ('response_format', 'json')]:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="question.{AUDIO_TYPES[mime]}"\r\nContent-Type: {mime}\r\n\r\n'.encode(), audio, f'\r\n--{boundary}--\r\n'.encode()]
    req = urllib.request.Request('https://api.openai.com/v1/audio/transcriptions', data=b''.join(parts),
        headers={'Authorization': 'Bearer ' + api_key, 'Content-Type': 'multipart/form-data; boundary=' + boundary}, method='POST')
    try:
        with (opener or urllib.request.build_opener(NoRedirect)).open(req, timeout=60) as response:
            raw = response.read(65537)
        if len(raw) > 65536: raise SpeechError('Transcription response too large')
        text = json.loads(raw).get('text')
        if not isinstance(text, str) or not text.strip(): raise SpeechError('No speech detected. Try again or type your question.')
        if len(text) > 4000: raise SpeechError('Transcript exceeds 4,000 characters. Record a shorter question.')
        return text.strip()
    except urllib.error.HTTPError as error:
        error.close()
        raise SpeechError(f'Transcription service returned HTTP {error.code}. Check the connection or type your question.') from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise SpeechError('Transcription unavailable. Try again or type your question.') from None
