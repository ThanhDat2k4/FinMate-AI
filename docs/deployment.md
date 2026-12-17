# Setup and tests · Cài đặt và kiểm thử

Use PowerShell, Python 3.12, Node.js 22.12+, npm, AWS CLI v2 and AWS SAM CLI. Use a separate lab account with access to Nova Lite via the APAC inference profile. The media bucket name is scoped to the account and Region. A second stack there can collide with the first.

Dùng PowerShell và các phiên bản trên. Chọn tài khoản lab riêng có quyền gọi Nova Lite qua APAC. Tên bucket phụ thuộc tài khoản và Region nên không tạo stack thứ hai trong cùng môi trường. Các bước triển khai AWS có thể phát sinh phí.

## Local checks · Kiểm thử cục bộ

Run from the repository root. Chạy từ thư mục gốc.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt -r tests/requirements.txt
$env:PYTHONPATH = "backend"
python -m pytest -q
Remove-Item Env:PYTHONPATH
sam validate --lint --region ap-southeast-1
sam build
npm.cmd ci --prefix frontend
```

## AWS SAM

Set the profile to your lab profile and verify the account before accepting changes. Confirm the changeset only for the lab. Use localhost as AppOrigin. AlertEmail is optional and requires SNS confirmation.

Thay tên profile, kiểm tra tài khoản và chỉ duyệt thay đổi cho stack lab. Dùng AppOrigin là http://localhost:5175. Nếu điền AlertEmail, xác nhận đăng ký SNS qua email.

```powershell
$env:AWS_PROFILE = "your-lab-profile"
$env:AWS_REGION = "ap-southeast-1"
aws sts get-caller-identity
Copy-Item samconfig.toml.example samconfig.toml
sam deploy --guided --stack-name finmate-lab --region ap-southeast-1
aws cloudformation describe-stacks --stack-name finmate-lab --query 'Stacks[0].Outputs'
Copy-Item frontend/.env.example frontend/.env.local
```

## React PWA

Copy the three outputs into the corresponding lines in frontend/.env.local. Never place secrets in Vite variables. Điền lần lượt ApiEndpoint, UserPoolId và UserPoolClientId vào ba dòng của tệp mẫu vừa sao chép. Không đưa khóa bí mật vào biến Vite.

```powershell
npm.cmd run build --prefix frontend
npm.cmd run dev --prefix frontend
```

Open http://localhost:5175. For Amplify Hosting, upload the contents of frontend/dist with index.html at the root, configure SPA rewrites for client routes and redeploy the lab backend with AppOrigin set to the exact HTTPS origin.

Mở http://localhost:5175. Khi dùng Amplify Hosting, tải nội dung frontend/dist với index.html ở cấp gốc, cấu hình chuyển tiếp đường dẫn SPA và cập nhật AppOrigin của stack lab theo đúng origin HTTPS. Kiểm tra lại đăng nhập và tải tệp. Xem [Workshop](workshop.md) để dọn tài nguyên.

