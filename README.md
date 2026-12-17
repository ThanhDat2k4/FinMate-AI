# FinMate AI

[Live demo · Dùng thử](https://production.d2bw882qh0vi8h.amplifyapp.com/) · [Workshop](docs/workshop.md) · [Architecture · Sơ đồ](docs/architecture/FinMate-AI.drawio) · [Cost · Chi phí](docs/cost.md) · [Tóm tắt kỹ thuật](docs/summary.md)

## English

Students often pay for several small items in a single outing. FinMate AI turns a sentence like “Ăn sáng 12k, gửi xe 8k” into two editable expenses. The amounts are in Vietnamese đồng and the calendar follows Vietnam time.

### Try it

1. Register with an email you control and verify the code. Use fictional data for the demo.
2. Add 120,000 VND of income. Enter the sentence above, check both draft rows and confirm once.
3. With an otherwise empty month, expect 20,000 VND in expenses and a difference of 100,000 VND. Compare the dashboard with the weekly chart for the same dates.
4. Try a sample receipt or a short Vietnamese recording. Discard the draft and verify that expenses stay unchanged.

### How it works

![FinMate AI architecture on AWS](docs/architecture/FinMate-AI.png)

AWS Amplify Hosting serves the React PWA. Amazon Cognito issues the ID token checked by API Gateway. Fifteen Python Lambda functions handle requests, media events and schedules in Singapore.

Text goes to Amazon Bedrock directly through the text handler. Photos and audio go to a private S3 bucket via presigned POST. Textract extracts receipt data. Transcribe processes audio in batches and EventBridge routes completion or failure. The app polls the job while a draft is prepared. A conditional confirmation writes expenses to DynamoDB. Bedrock uses an APAC inference profile, so inference may occur outside Singapore.

### Run and operate

Follow the [setup and test instructions](docs/deployment.md). The repository contains the React app in `frontend/`, Python handlers and helpers in `backend/`, pytest cases in `tests/` and AWS SAM resources in `template.yaml`. Use an isolated AWS account for the workshop. The [workshop](docs/workshop.md) covers access boundaries, alerts and cleanup.

## Tiếng Việt

Một buổi sáng có thể chỉ tốn 12.000 đồng tiền ăn và 8.000 đồng gửi xe. Nếu phải điền hai biểu mẫu, người dùng dễ bỏ qua những khoản nhỏ này. FinMate AI cho phép nhập cả hai trong một câu, xem lại từng dòng rồi mới lưu.

### Dùng thử

1. Đăng ký bằng email của bạn và xác nhận mã. Chỉ dùng dữ liệu giả khi thử.
2. Thêm khoản thu 120.000 đồng. Nhập “Ăn sáng 12k, gửi xe 8k”, kiểm tra hai khoản rồi xác nhận một lần.
3. Nếu tháng đó chưa có giao dịch khác, tổng chi là 20.000 đồng và chênh lệch thu–chi là 100.000 đồng. Mở Xu hướng và chọn tuần chứa ngày vừa nhập.
4. Tải hóa đơn mẫu hoặc ghi âm một câu tiếng Việt. Hủy bản nháp rồi kiểm tra tổng chi vẫn giữ nguyên.

### Kiến trúc và vận hành

AWS Amplify Hosting phân phối ứng dụng React. API Gateway xác thực ID token do Cognito cấp. Hệ thống có 15 hàm Lambda tại Singapore, gồm các hàm phục vụ API, xử lý sự kiện và chạy theo lịch.

Văn bản được gửi qua Lambda đến Bedrock. Với ảnh và âm thanh, trình duyệt tải tệp thẳng lên S3 bằng biểu mẫu POST ký sẵn. Textract đọc hóa đơn. Transcribe xử lý ghi âm theo lô và EventBridge chuyển sự kiện thành công hoặc thất bại đến hàm tương ứng. Ứng dụng hỏi trạng thái tác vụ trong lúc chờ. Khi người dùng xác nhận, hệ thống ghi khoản chi vào DynamoDB với điều kiện chống lưu trùng. Bedrock có thể xử lý yêu cầu tại Region khác trong APAC.

Mã giao diện nằm trong `frontend/`, mã Python trong `backend/`, kiểm thử trong `tests/` và cấu hình AWS SAM trong `template.yaml`. Xem [hướng dẫn triển khai](docs/deployment.md) và [bài thực hành](docs/workshop.md) để chạy thử, kiểm tra cảnh báo và dọn tài nguyên.

**Author · Tác giả** — Nguyễn Thành Đạt

