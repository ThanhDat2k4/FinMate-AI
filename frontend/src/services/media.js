import { ApiError } from './api.js';

async function decode(file) {
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    return image;
  } catch {
    throw new Error('Thiết bị chưa đọc được ảnh này. Hãy chọn JPEG hoặc PNG.');
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function receiptImage(file) {
  const image = await decode(file);
  const scale = Math.min(1, 2000 / Math.max(image.naturalWidth, image.naturalHeight));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Trình duyệt không hỗ trợ chuyển ảnh sang JPEG.');
  context.fillStyle = '#fff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.82));
  if (!jpeg?.size || jpeg.type !== 'image/jpeg') throw new Error('Không thể chuyển ảnh sang JPEG.');
  return new File([jpeg], 'hoa-don.jpg', { type: jpeg.type });
}

export async function uploadMedia(api, kind, file, signal) {
  const limit = (kind === 'receipt' ? 5 : 10) * 1024 * 1024;
  if (!file.size || file.size > limit) throw new Error('Tệp cần nhỏ hơn hoặc bằng ' + (limit / 1024 / 1024) + ' MB.');
  const post = await api('/upload-url', {
    method: 'POST', body: { type: kind, contentType: file.type, sizeBytes: file.size }, signal,
  });
  const form = new FormData();
  for (const [key, value] of Object.entries(post.fields)) form.append(key, value);
  form.append('file', file);
  let result;
  try {
    result = await fetch(post.uploadUrl, { method: 'POST', body: form, signal });
  } catch (error) {
    if (signal.aborted) throw error;
    const issue = new ApiError('UPLOAD_UNKNOWN', 'Chưa xác nhận được tệp đã lên S3. Hãy kiểm tra trạng thái trước khi tải lại.');
    issue.jobId = post.jobId;
    throw issue;
  }
  if (!result.ok) throw new ApiError('UPLOAD_FAILED', 'Tải tệp lên S3 thất bại. Hãy chọn tệp và thử lại.', result.status);
  return post.jobId;
}
