# FinMate AI workshop · Bài thực hành

Use a separate AWS account and fictional receipts. Allow 75–90 minutes, excluding scheduled runs. Follow [deployment](deployment.md) first.

Dùng tài khoản AWS riêng và dữ liệu giả. Dự kiến 75–90 phút, chưa tính thời gian chờ lịch. Bắt đầu với [triển khai](deployment.md).

| Lab | English | Tiếng Việt |
|---|---|---|
| 1 · Identity | Sign up, verify the email and sign in. A second test account must see only its own ledger. | Đăng ký, xác nhận email, đăng nhập. Tài khoản thử thứ hai chỉ được thấy giao dịch của chính mình. |
| 2 · Ledger | Set a 25,000 VND spending limit. With no earlier expenses, confirm 12,000 and 8,000 VND. Check 80%. Add 5,000 VND and check 100%. | Đặt hạn mức 25.000 đồng vào tháng trống. Xác nhận hai khoản 12.000 và 8.000 đồng để đạt 80%. Thêm 5.000 đồng để đạt 100%. |
| 3 · Media | Upload a sample JPEG. Check the POST to S3, poll the job and discard the draft. Record a short phrase and inspect its draft before saving. | Tải ảnh JPEG mẫu, kiểm tra POST đến S3 và trạng thái job. Hủy nháp và kiểm tra tổng chi không đổi. Ghi âm câu ngắn rồi xem lại trước khi lưu. |
| 4 · Trends | Compare weekly spending with the ledger. Check that an empty week has zero expense. Export CSV through the authenticated export API. | Đối chiếu chi theo tuần với lịch sử. Tuần trống có tổng chi bằng 0. Xuất CSV qua API có xác thực. |
| 5 · Monitoring | Inspect Lambda logs and the Errors metric. TextErrorsAlarm evaluates a sum of at least one error over five minutes. An optional system SNS topic sends operational alerts separately from user messages. | Xem log Lambda và metric Errors. TextErrorsAlarm theo dõi tổng lỗi của hàm nhập văn bản, ngưỡng một lỗi trong 5 phút. SNS cảnh báo hệ thống tách riêng với thông báo người dùng. |

Daily reminders run at 21:00 and weekly summaries at 20:00 Sunday, Vietnam time. Verify scheduled invocations separately. Check email subscriptions before testing delivery.

Lịch nhắc hằng ngày lúc 21:00 và tổng kết Chủ nhật lúc 20:00 theo giờ Việt Nam. Kiểm tra riêng từng lượt chạy và xác nhận đăng ký email trước khi thử nhận thư.

## Troubleshooting · Xử lý sự cố

Check AppOrigin for CORS errors. A recording can take longer than the polling window. Check the existing job before uploading again. A failed AI extraction may require manual entry. Deleting an expense with an attachment may return 409.

Khi gặp lỗi CORS, đối chiếu AppOrigin. Nếu ghi âm xử lý lâu, kiểm tra job cũ trước khi tải lại. Có thể nhập tay khi AI không tách được khoản chi. Xóa khoản chi kèm tệp có thể trả 409.

## Cleanup · Dọn dẹp

Verify the lab account, Region and bucket output. Empty only the lab bucket. Run `sam delete --stack-name finmate-lab --region ap-southeast-1` and verify DELETE_COMPLETE. Check for remaining Transcribe jobs, log groups, deployment artifacts and any separately created Amplify app.

Kiểm tra tài khoản, Region và tên bucket từ Outputs. Chỉ làm rỗng bucket lab rồi chạy lệnh trên. Kiểm tra trạng thái xóa và rà các tác vụ Transcribe, nhóm log, gói triển khai và ứng dụng Amplify tạo riêng.

