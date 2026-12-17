import { useEffect, useRef, useState } from 'react';
import { Camera, Mic, Send, Square, X } from 'lucide-react';
import { Notice } from './ui.jsx';
import { receiptImage, uploadMedia } from './services/media.js';

const recordingFormats = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm'];

function closeRecording(active) {
  clearInterval(active.timer);
  clearTimeout(active.limit);
  cancelAnimationFrame(active.frame);
  active.stream?.getTracks().forEach((track) => track.stop());
  active.audio?.close().catch(() => {});
}

export default function QuickInput({ api, submitText, onJob, online, blocked, route, reminder, bottomNavigation }) {
  const [text, setText] = useState('');
  const [status, setStatus] = useState('');
  const [message, setMessage] = useState('');
  const [isError, setIsError] = useState(false);
  const [duration, setDuration] = useState(0);
  const [recording, setRecording] = useState(false);
  const fileInput = useRef(null);
  const canvas = useRef(null);
  const composer = useRef(null);
  const recorder = useRef(null);
  const transfer = useRef(null);
  const mounted = useRef(true);
  const busy = useRef(false);

  useEffect(() => {
    mounted.current = true;
    const observer = new ResizeObserver(([entry]) => {
      const height = entry.target.getBoundingClientRect().height;
      document.documentElement.style.setProperty('--composer-height', height + 'px');
    });
    observer.observe(composer.current);
    return () => {
      mounted.current = false;
      observer.disconnect();
      document.documentElement.style.removeProperty('--composer-height');
      transfer.current?.abort();
      const active = recorder.current;
      if (active) {
        active.cancelled = true;
        if (active.recorder?.state === 'recording') active.recorder.stop();
        closeRecording(active);
      }
    };
  }, []);

  useEffect(() => {
    const active = recorder.current;
    if (active) {
      active.cancelled = true;
      if (active.recorder?.state === 'recording') active.recorder.stop();
    }
  }, [route]);

  function show(text, error = true) {
    if (!mounted.current) return;
    setMessage(text);
    setIsError(error);
  }

  async function upload(kind, original) {
    if (busy.current) return;
    if (!navigator.onLine) {
      show('Kết nối mạng để tải ảnh hoặc ghi âm.');
      return;
    }
    busy.current = true;
    const controller = new AbortController();
    transfer.current = controller;
    setStatus(kind === 'receipt' ? 'Đang chuẩn bị và tải hóa đơn…' : 'Đang tải bản ghi âm…');
    show('');
    try {
      const file = kind === 'receipt' ? await receiptImage(original) : original;
      controller.signal.throwIfAborted();
      const id = await uploadMedia(api, kind, file, controller.signal);
      if (mounted.current) onJob(id, kind, true);
    } catch (issue) {
      if (!controller.signal.aborted) {
        show(issue.message);
        if (issue.jobId) onJob(issue.jobId, kind, false);
      }
    } finally {
      transfer.current = null;
      busy.current = false;
      if (mounted.current) setStatus('');
    }
  }

  function drawWave(active, analyser) {
    if (recorder.current !== active || active.cancelled) return;
    const context = canvas.current?.getContext('2d');
    if (context) {
      const { width, height } = context.canvas;
      analyser.getByteTimeDomainData(active.samples);
      context.clearRect(0, 0, width, height);
      context.strokeStyle = '#287957';
      context.lineWidth = 2;
      context.beginPath();
      active.samples.forEach((point, index) => {
        context[index === 0 ? 'moveTo' : 'lineTo']((index / (active.samples.length - 1)) * width, (point / 255) * height);
      });
      context.stroke();
    }
    active.frame = requestAnimationFrame(() => drawWave(active, analyser));
  }

  function stopRecording(cancelled = false) {
    const active = recorder.current;
    if (!active) return;
    active.cancelled ||= cancelled;
    if (active.recorder?.state === 'recording') active.recorder.stop();
  }

  async function startRecording() {
    if (!navigator.onLine) return show('Kết nối mạng để ghi âm khoản chi.');
    if (busy.current || recorder.current) return;
    const mimeType = recordingFormats.find((type) => window.MediaRecorder?.isTypeSupported?.(type));
    if (!mimeType || !navigator.mediaDevices?.getUserMedia) {
      return show('Thiết bị cần hỗ trợ micro và định dạng WebM hoặc MP4. Hãy mở bằng localhost hoặc HTTPS.');
    }
    const active = { chunks: [] };
    recorder.current = active;
    setStatus('Đang mở micro…');
    show('');
    try {
      active.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!mounted.current || active.cancelled) {
        closeRecording(active);
        recorder.current = null;
        if (mounted.current) setStatus('');
        return;
      }
      active.recorder = new MediaRecorder(active.stream, { mimeType });
      active.recorder.ondataavailable = (event) => {
        if (event.data.size) active.chunks.push(event.data);
      };
      active.recorder.onerror = () => {
        active.cancelled = true;
        closeRecording(active);
        recorder.current = null;
        if (mounted.current) {
          setRecording(false);
          setStatus('');
          show('Trình duyệt không thể tiếp tục ghi âm.');
        }
      };
      active.recorder.onstop = () => {
        closeRecording(active);
        recorder.current = null;
        if (!mounted.current) return;
        setRecording(false);
        setStatus('');
        if (active.cancelled) return;
        const type = active.recorder.mimeType.split(';')[0] || mimeType.split(';')[0];
        upload('voice', new File(active.chunks, 'ghi-am.' + type.split('/')[1], { type }));
      };
      active.recorder.start();
      const started = performance.now();
      active.timer = setInterval(() => setDuration(Math.min(60, Math.floor((performance.now() - started) / 1000))), 200);
      active.limit = setTimeout(() => stopRecording(), 60000);
      setDuration(0);
      setStatus('');
      setRecording(true);
      if (window.AudioContext) {
        try {
          active.audio = new AudioContext();
          const analyser = active.audio.createAnalyser();
          analyser.fftSize = 256;
          active.samples = new Uint8Array(analyser.fftSize);
          active.audio.createMediaStreamSource(active.stream).connect(analyser);
          active.audio.resume().catch(() => {});
          drawWave(active, analyser);
        } catch {
          // Vẫn ghi âm khi thiết bị không tạo được bộ hiển thị sóng.
        }
      }
    } catch (issue) {
      closeRecording(active);
      recorder.current = null;
      if (mounted.current) {
        setStatus('');
        if (!active.cancelled) show(issue.name === 'NotAllowedError' ? 'Hãy cấp quyền micro để ghi âm.' : 'Không thể mở micro trên thiết bị này.');
      }
    }
  }

  async function send(event) {
    event.preventDefault();
    if (!text.trim() || busy.current || recording || status) return;
    busy.current = true;
    show('');
    setStatus('Đang tiếp nhận…');
    try {
      const queued = await submitText(text.trim());
      if (!mounted.current) return;
      setText('');
      if (queued) show('Đã lưu nội dung vào hàng đợi trên thiết bị.', false);
    } catch (issue) {
      show(issue.message);
    } finally {
      busy.current = false;
      if (mounted.current) setStatus('');
    }
  }

  return <section className="composer" aria-label="Nhập nhanh khoản chi" ref={composer}>
    <div className="composer-inner">
      <Notice error={isError}>{message}</Notice>
      {status && <p className="text-sm" role="status">{status}</p>}
      {recording && <div className="recorder">
        <canvas ref={canvas} width="220" height="32" aria-hidden="true" />
        <span aria-label="Thời gian ghi">{duration === 60 ? '01:00' : '00:' + String(duration).padStart(2, '0')}</span>
        <button type="button" className="button soft" onClick={() => stopRecording()}><Square size={15} />Dừng ghi</button>
        <button type="button" className="icon-button" aria-label="Hủy ghi âm" onClick={() => stopRecording(true)}><X size={19} /></button>
      </div>}
      {reminder}
      <form className="composer-form" onSubmit={send}>
        <div className="composer-text">
          <input aria-label="Nhập nhanh khoản chi" placeholder="Ví dụ: Ăn trưa 35k, gửi xe 5k" maxLength={1000}
            value={text} onChange={(event) => setText(event.target.value)} disabled={recording || blocked} />
          <button className="icon-button send-button" aria-label="Gửi khoản chi" disabled={!text.trim() || Boolean(status) || recording || blocked}><Send size={19} /></button>
        </div>
        <div className="media-tools">
          <input className="sr-only" tabIndex={-1} ref={fileInput} type="file" accept="image/*" capture="environment"
            aria-label="Chọn ảnh hóa đơn" onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) upload('receipt', file);
            }} />
          <button type="button" className="button quiet" disabled={Boolean(status) || recording || blocked}
            onClick={() => online ? fileInput.current.click() : show('Kết nối mạng để tải hóa đơn.')}><Camera size={19} />Camera</button>
          <button type="button" className="button quiet" disabled={Boolean(status) || recording || blocked} onClick={startRecording}><Mic size={19} />Micro</button>
        </div>
      </form>
      {bottomNavigation}
    </div>
  </section>;
}
