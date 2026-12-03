/* Speech adapters have no chart access and never invoke the clinical agent. */
(function(root) {
  class Recorder {
    constructor({mediaDevices, MediaRecorder, upload, onState, onTranscript, maxMs = 60000}) {
      Object.assign(this, {mediaDevices, MediaRecorder, upload, onState, onTranscript, maxMs});
      this.generation = 0; this.phase = 'idle';
    }
    emit(phase, message) { this.phase = phase; this.onState(phase, message); }
    release() { this.stream?.getTracks().forEach(t => t.stop()); this.stream = null; clearTimeout(this.timer); }
    cancel() {
      this.generation++; this.abort?.abort(); this.abort = null;
      if (this.recorder?.state === 'recording') this.recorder.stop();
      this.release(); this.recorder = null; this.emit('idle', 'Recording cancelled. Your question is unchanged.');
    }
    async start() {
      if (this.phase !== 'idle') return;
      const generation = ++this.generation;
      const current = () => generation === this.generation;
      this.emit('permission', 'Waiting for microphone permission…');
      try {
        const stream = await this.mediaDevices.getUserMedia({audio:true, video:false});
        if (!current()) { stream.getTracks().forEach(t => t.stop()); return; }
        this.stream = stream;
        const mime = ['audio/webm;codecs=opus','audio/mp4','audio/ogg;codecs=opus'].find(t => this.MediaRecorder.isTypeSupported(t));
        if (!mime) throw new Error('Audio recording is unsupported in this browser. Please type your question.');
        const recorder = this.recorder = new this.MediaRecorder(stream, {mimeType:mime});
        const chunks = []; let size = 0;
        recorder.ondataavailable = event => {
          if (!current()) return;
          size += event.data.size;
          if (size > 8 * 1024 * 1024) { this.cancel(); this.emit('idle', 'Recording too large. Please record a shorter question.'); }
          else if (event.data.size) chunks.push(event.data);
        };
        recorder.onerror = () => { if (current()) { this.cancel(); this.emit('idle','Recording failed. Try again or type your question.'); } };
        recorder.onstop = async () => {
          if (!current()) return;
          this.release(); this.recorder = null;
          if (!size) { this.emit('idle','No audio captured. Try again.'); return; }
          this.emit('transcribing','Transcribing with OpenAI…');
          this.abort = new AbortController();
          const timeout = setTimeout(() => this.abort?.abort(), 65000);
          try {
            const text = await this.upload(new Blob(chunks,{type:mime}), this.abort.signal);
            if (current()) { this.emit('idle','Review the transcript, then use it as your question.'); this.onTranscript(text); }
          } catch(error) { if (current()) this.emit('idle',error.name === 'AbortError' ? 'Transcription timed out. Try again or type your question.' : error.message); }
          finally { clearTimeout(timeout); if (current()) this.abort = null; }
        };
        recorder.start(1000); this.emit('recording','Recording… Stop when finished. Maximum 60 seconds.');
        this.timer = setTimeout(() => this.stop(), this.maxMs);
      } catch(error) {
        if (!current()) return;
        this.release(); this.recorder = null;
        this.emit('idle',error.name === 'NotAllowedError' ? 'Microphone permission denied. You can still type your question.' : error.message || 'Microphone unavailable.');
      }
    }
    stop() { if (this.recorder?.state === 'recording') { this.recorder.stop(); this.release(); } }
  }
  async function upload(blob, signal) {
    const response = await fetch('/api/speech/transcribe', {method:'POST',signal,
      headers:{'Content-Type':blob.type,'X-Clinical-Workspace':'1'},body:blob});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Transcription unavailable');
    if (typeof result.text !== 'string' || !result.text.trim() || result.text.length > 4000) throw new Error('Invalid transcript. Please try again.');
    return result.text;
  }
  function localVoice(synth) { return synth?.getVoices().find(v => v.localService && /^en(?:-|$)/i.test(v.lang)); }
  root.ClinicalSpeech = {Recorder,upload,localVoice};
  if (typeof module !== 'undefined') module.exports = root.ClinicalSpeech;
})(typeof window !== 'undefined' ? window : globalThis);
