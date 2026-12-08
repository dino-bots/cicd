# cicd

CI/CD dùng chung cho các bot của `dino-bots`: PR → CI trên máy GitHub → merge `main` → runner tự host deploy an toàn
(git fast-forward tại chỗ, chỉ restart tiến trình pm2 đang chạy, health check, tự quay về khi lỗi).

- Hướng dẫn: [docs/cicd.md](docs/cicd.md)
- Mẫu cho bot mới: [templates/bot/](templates/bot/)
- Test: `python3 -m unittest discover -s tests` (Python ≥ 3.11)

Repo này public và không chứa secret, cổng hay hostname.
