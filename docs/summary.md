# FinMate AI

FinMate AI giúp sinh viên ghi lại các khoản thu, chi và theo dõi ngân sách cá nhân.

## Problem Statement

Một bữa ăn hay một lượt gửi xe chỉ mất vài giây để thanh toán, nhưng ghi lại giao dịch thường cần mở ứng dụng, chọn danh mục rồi nhập số tiền. Nếu bỏ qua nhiều khoản nhỏ, cuối tháng người dùng khó biết mình đã chi bao nhiêu cho từng việc. FinMate AI tập trung vào sinh viên sống tự lập, có nguồn tiền từ trợ cấp hoặc việc làm thêm và muốn theo dõi những khoản phát sinh hằng ngày.

Proposal đặt ra ba việc có thể kiểm tra trong buổi demo. Người dùng ghi được khoản chi bằng cách nhập tay, gõ một câu, chụp hóa đơn hoặc ghi âm. Khoản chi do AI đề xuất chỉ vào sổ sau khi người dùng xem và xác nhận. Từ các giao dịch đã ghi, ứng dụng phải hiển thị được tổng thu, tổng chi và mức sử dụng ngân sách trong kỳ.

## Proposed Solution

FinMate AI là ứng dụng web có thể cài đặt (PWA), dùng tiếng Việt và đơn vị VND. Trang Tổng quan hiển thị chênh lệch giữa thu và chi đã ghi, mức dùng ngân sách và các giao dịch gần đây. Báo cáo tháng so sánh chi với tháng trước và ước tính chi cuối tháng từ mức chi trung bình mỗi ngày. Màn hình Xu hướng hiển thị chi theo danh mục trong khoảng 1–12 tuần, tính từ thứ Hai đến Chủ nhật theo giờ Việt Nam và đánh dấu những tuần chưa kết thúc.

Người dùng có thể ghi thu và chi thủ công, quản lý danh mục, xuất CSV và yêu cầu xóa tài khoản. Với một câu như “Mua bánh mì 12.000đ, gửi xe 8.000đ”, AI đề xuất hai dòng khoản chi để người dùng kiểm tra, sửa hoặc bỏ. Cơ chế xem lại này cũng áp dụng cho hóa đơn và ghi âm.

| Thành phần | Vai trò trong dự án |
| --- | --- |
| AWS Amplify Hosting | Phục vụ giao diện React qua HTTPS. Bản build Vite được phát hành từ ZIP lên nhánh `production`. |
| Amazon Cognito và API Gateway | Cognito quản lý tài khoản và cấp token. API Gateway REST ở stage `prod` xác thực yêu cầu nghiệp vụ trước khi chuyển tới Lambda. |
| AWS Lambda và DynamoDB | 15 Lambda chạy Python 3.12, xử lý API, sự kiện và lịch. Bảng `ExpenseTable` lưu hồ sơ, giao dịch, ngân sách, bản nháp và thông báo theo người dùng. Hai chỉ mục `GSI1` và `GSI2` phục vụ tổng kết tuần và nhắc ghi chép. |
| Amazon S3 | Nhận ảnh, âm thanh và bản chép lời trong bucket riêng tư, mã hóa SSE-S3. Trình duyệt tải tệp trực tiếp bằng presigned POST để API chỉ xử lý yêu cầu cấp quyền tải. |
| Textract, Transcribe và Bedrock | Textract lấy các trường trên hóa đơn. Transcribe Batch chép lời tiếng Việt. Bedrock Nova Lite dùng văn bản, kết quả OCR hoặc bản chép lời để đề xuất khoản chi và viết nhận xét tuần từ số liệu tổng hợp. |
| Amazon EventBridge | Hai Rule xử lý kết quả thành công hoặc thất bại từ Transcribe. EventBridge Scheduler chạy tổng kết tuần và nhắc ghi chép theo giờ Việt Nam. |
| CloudWatch và SNS | CloudWatch thu thập log và metric. SNS có `SystemAlarmTopic` cho cảnh báo lỗi hệ thống và `AlertTopic` cho thông báo của ứng dụng. Sơ đồ gom cả hai vào một icon SNS. |
| AWS SAM, CloudFormation và IAM | Template khai báo tài nguyên, route, sự kiện và quyền của Lambda để triển khai lại và rà soát các thay đổi trước khi áp dụng. |

Backend gọi Bedrock từ Singapore qua profile `apac.amazon.nova-lite-v1:0`. Profile có thể định tuyến yêu cầu suy luận tới Region khác trong APAC.

## End-to-End Workflow

### Mở ứng dụng và xác thực

Người dùng mở PWA từ Amplify Hosting. Amazon Cognito xử lý đăng ký, xác nhận email và đăng nhập. Ứng dụng gửi ID token khi gọi API Gateway. Lambda lấy định danh từ claim `sub` để truy cập phân vùng `USER#<sub>` trong DynamoDB. Route `/health` dùng để kiểm tra dịch vụ và truy cập được trước khi đăng nhập.

Khi nhập tay, người dùng chọn ngày giao dịch, nội dung, danh mục và số tiền. Hệ thống dùng số nguyên VND và xác định kỳ theo múi giờ `Asia/Ho_Chi_Minh`. Khi sửa khoản chi, API kiểm tra trường `version` để phát hiện bản ghi đã được cập nhật từ phiên khác.

### Tạo bản nháp từ văn bản, hóa đơn hoặc ghi âm

- **Văn bản.** `TextExpenseFunction` tiếp nhận `POST /expenses/text`, giữ chỗ cho job theo `Idempotency-Key` và kiểm tra hạn mức dùng AI trước khi gọi Bedrock. Sau khi kiểm tra cấu trúc JSON, số tiền và ngày giao dịch, Lambda lưu kết quả hợp lệ ở trạng thái `PREVIEW`.
- **Hóa đơn.** Ứng dụng chuẩn bị tệp JPEG rồi gọi `POST /upload-url`. `MediaUploadFunction` tạo job `AWAITING_UPLOAD` và cấp form ký sẵn có hiệu lực 300 giây. Sau khi trình duyệt tải tệp lên `receipts/` bằng POST multipart, sự kiện `ObjectCreated:Post` gọi `ReceiptFunction`. Hàm dùng Textract `AnalyzeExpense` lấy dữ liệu OCR, gửi các trường đã trích cho Bedrock và lưu bản nháp hoặc trạng thái `FAILED`.
- **Ghi âm.** PWA giới hạn mỗi lượt ghi ở 60 giây. Tệp tải lên `voices/` kích hoạt `StartVoiceFunction`, khởi chạy Transcribe Batch với ngôn ngữ `vi-VN`. Transcribe đọc audio từ S3, ghi JSON vào `transcripts/<jobId>.json` và phát sự kiện trạng thái. EventBridge chuyển `COMPLETED` cho `TranscriptFunction` để đọc JSON, gọi Bedrock rồi lưu bản nháp. Sự kiện `FAILED` được chuyển cho `TranscribeFailedFunction` để cập nhật job.

Sau khi tải tệp, PWA đọc `GET /jobs/{jobId}` theo chu kỳ hai giây, tối đa 60 giây mỗi lượt chờ. Nếu tệp còn được xử lý, người dùng có thể mở lại job. Khi xác nhận bản nháp, `JobsFunction` cập nhật job sang `CONFIRMED` và tạo các bản ghi `EXPENSE#` trong cùng một giao dịch DynamoDB có điều kiện. Xác nhận lại job đã hoàn tất trả `409`. Khi người dùng hủy bản nháp, trạng thái chuyển sang `DISCARDED`.

### Xem báo cáo và nhận thông báo

Ứng dụng lấy tổng thu, tổng chi và chênh lệch qua `/summary`. Màn hình Xu hướng dùng `/trends/weekly` để đọc chi theo tuần. Ngưỡng cảnh báo 80% và 100% tính trên tổng chi so với hạn mức tháng. Hệ thống ghi thông báo trong ứng dụng vào DynamoDB và dùng cờ theo từng ngưỡng để tránh gửi lặp.

Lịch 20:00 Chủ nhật gọi `WeeklyAdvisorFunction`. Hàm đọc hồ sơ bật tổng kết qua `GSI1`, cộng chi trong bảy ngày và nhờ Bedrock viết nhận xét. Lịch 21:00 hằng ngày gọi `DailyReminderFunction`. Hàm đọc `GSI2` và nhắc những người đã bật tùy chọn nhưng chưa ghi khoản thu hoặc chi trong ngày. Hai lịch dùng giờ Việt Nam và dùng bản ghi đánh dấu để tránh xử lý trùng. Email nghiệp vụ đi qua `AlertTopic` nếu người dùng bật và xác nhận đăng ký. SNS lọc các đăng ký theo `userId`.

Hệ thống lưu log CloudWatch trong 14 ngày. `TextErrorsAlarm` theo dõi chỉ số `AWS/Lambda Errors` của `TextExpenseFunction`. Khi tổng lỗi đạt ít nhất một trong kỳ 300 giây và Alarm chuyển sang `ALARM`, `AlarmActions` gửi thông báo tới `SystemAlarmTopic` để chuyển tiếp vào hộp thư vận hành.

### Thực hành trong workshop

Workshop có bản tiếng Việt và tiếng Anh, dự kiến 75–90 phút, chưa gồm thời gian chờ lịch thực chạy. Người học chuẩn bị tài khoản AWS cho lab, AWS CLI v2, SAM CLI, Python 3.12, Node.js/npm, trình duyệt và email thử. Tài khoản lab cần quyền triển khai ở Singapore và quyền gọi model Bedrock. Giao diện chạy localhost trong bài thực hành để kết nối với stack lab của từng người.

| Phần | Thao tác và kết quả cần đối chiếu |
| --- | --- |
| Lab 1 · 20 phút | Kiểm tra, build và triển khai SAM. Lấy CloudFormation Outputs để cấu hình giao diện. Thử `/health`, đăng nhập và kiểm tra hai GSI đã `ACTIVE`. |
| Lab 2 · 25 phút | Ghi thu 120.000đ và hai khoản chi 12.000đ, 8.000đ. So khớp giao dịch đã xác nhận với Tổng quan và Xu hướng. Thử tải hóa đơn JPEG mẫu và ghi âm để xem bản nháp. |
| Lab 3 · 20 phút | Kiểm tra hai lịch, tùy chọn nhắc, thông báo, log và metric. Nếu chưa đến giờ chạy, dùng kết quả giả lập và ghi rõ nguồn khi trình bày. |
| Dọn dẹp · 10 phút | Xác nhận tài khoản, Region và tên stack lab. Làm rỗng bucket lab, xóa stack, chờ `DELETE_COMPLETE` và rà tài nguyên còn sót, kể cả các job Transcribe tạo ngoài stack. |

## Additional (Optional)

### Kết quả đã kiểm chứng

| Phép thử | Kết quả ghi nhận |
| --- | --- |
| Amplify và Cognito | Deployment số 1 đạt `SUCCEED`. Trang HTTPS và các route đã thử trả `200`. Tài khoản thử đăng nhập bằng SRP, gọi được API từ origin Amplify và tải tệp lên S3. Các tài khoản thử được dọn sau kiểm tra. |
| Thu, chi và Xu hướng | Trong ca thử trên AWS, thu 120.000đ, chi 30.000đ và chênh lệch 90.000đ. API Xu hướng tuần trả tổng chi 30.000đ. Xác nhận bản nháp lần hai trả `409`. Ứng dụng ghi một thông báo cho mỗi mốc 80% và 100%. |
| Hóa đơn và ghi âm | Sau khi chuyển sang Amplify, ảnh JPEG mẫu lên bản nháp 40.000đ sau 6,2 giây. Tệp WebM tổng hợp cho hai khoản 12.000đ và 8.000đ sau 16,6 giây. Cả hai số đo tính từ phản hồi của S3 đến lúc API trả bản nháp. |
| Cảnh báo lỗi hệ thống | Lượt chuyển trạng thái thủ công bằng `SetAlarmState` lúc 22:34 ngày 30/11/2026 có action `Succeeded`. Chủ hộp thư xác nhận đã nhận email thử và Alarm đã về `OK`. Phép thử kiểm tra đường gửi qua SNS bằng trạng thái đặt thủ công. |

Hồ sơ kiểm thử cục bộ ghi nhận 98 ca pytest và 10 kiểm tra con đã qua, cùng Vite build và SAM validate/build. Các ca giao diện trên Chrome ở độ rộng 320, 390, 768 và 1280 px dùng dữ liệu giả lập. Kết quả trên AWS được ghi trong hồ sơ phát hành và bàn giao.

### Các trường hợp còn cần theo dõi

Nhập nhanh đã xử lý đúng các ví dụ trong một số lượt thử. Ở hai lượt quay PWA, kết quả từ Bedrock không qua bước kiểm tra dữ liệu, Lambda ghi `InvalidExtraction` và API trả `500`. Kịch bản demo có bước nhập tay dự phòng. API cũng trả `409` khi xóa riêng khoản chi có tệp đính kèm. Nếu mất mạng khi gửi giao dịch nhập tay, người dùng cần xem lại lịch sử trước khi gửi lại vì API chưa chống trùng cho thao tác này.

Đăng nhập trong lượt kiểm thử AWS dùng tài khoản do quản trị viên tạo. OTP và khôi phục mật khẩu qua hộp thư, camera, HEIC và micro trên thiết bị thật còn cần ca thử riêng. Hai lịch đã được xác nhận ở mức cấu hình. Bằng chứng gửi và nhận email từ lịch cần được ghi nhận theo từng lượt. Thư đã xác nhận trong bảng trên là thư thử của cảnh báo hệ thống.

## Cost

Tổng dự toán là **khoảng 13,05 USD/tháng trước thuế** tại Singapore. Phép tính giả định 100 người dùng hoạt động mỗi tháng, 25.000 yêu cầu REST, 1.000 trang hóa đơn, 125 phút Transcribe Batch và 50.030 lượt Lambda. Các mức dưới đây lấy từ dự toán ngày 30/11/2026 và có thể được đối chiếu với AWS Billing khi có dữ liệu vận hành.

| Khoản dự toán | Căn cứ | USD/tháng |
| --- | --- | ---: |
| AWS Pricing Calculator | Năm dòng gồm Textract 10,00, Transcribe 0,75, API Gateway 0,11, Lambda cơ sở 0,22 và Lambda nhắc ngày 0,00 sau làm tròn. | 11,08 |
| Backend tính bổ sung | Chủ yếu là Bedrock và CloudWatch, cùng chi phí S3, DynamoDB và các hạng mục tính theo hạn mức như Cognito, SNS, Scheduler và truyền dữ liệu. | ≈ 1,67 |
| Amplify Hosting | Giả định 2 GB truyền ra và 0,001 GB-tháng lưu trữ ngoài hạn mức. Frontend build cục bộ rồi tải lên theo hình thức thủ công. | ≈ 0,30 |
| **Tổng trước thuế** | **Backend 12,75 USD cộng Hosting khoảng 0,30 USD.** | **≈ 13,05** |

Textract chiếm phần lớn chi phí do giả định đọc 1.000 trang hóa đơn mỗi tháng. Các giả định về số phút âm thanh, token Bedrock, dung lượng log và hạn mức còn lại cũng ảnh hưởng tới hóa đơn. Dự toán chưa tính chi phí tạo chỉ mục lần đầu, DynamoDB PITR và số lượt thử lại vượt tải giả định.
