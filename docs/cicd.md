# CI/CD chung cho bot trên dinomini

Mọi bot đi chung một đường: **nhánh → PR → CI trên máy GitHub → merge `main` → runner `dinomini` tự deploy**.
Logic nằm ở repo public này (`dino-bots/cicd`: `cicd/`, `.github/workflows/bot-ci.yml`, `bot-deploy.yml`); mỗi bot chỉ có
`.github/workflows/ci.yml` và `deploy/dinomini.toml`. Thiết kế và sổ hạ tầng nằm ở repo private `dino-bots/dinomini-infra`.

> Repo này public: không đưa vào đây secret, cổng, hostname hay tên tiến trình cụ thể.

## 1. Làm việc hằng ngày trên Dino Studio

```sh
gh repo clone dino-bots/<bot> /Volumes/ProArt_1TB/Projects/<bot>
cd /Volumes/ProArt_1TB/Projects/<bot>
python3.11 -m venv venv && venv/bin/pip install -r requirements.txt   # cấu hình dev riêng, không chép secret production
git switch -c <việc>
# sửa code, chạy thử…
git push -u origin <việc> && gh pr create --fill
```

- PR chạy **CI**: chặn tệp riêng tư, đọc `deploy/dinomini.toml`, cài thư viện, `compileall`, `unittest` nếu có `tests/`.
  Code PR **không bao giờ** chạy trên dinomini.
- Merge vào `main` → CI chạy lại → xanh thì job **deploy** chạy trên dinomini. Kết quả xem ở tab Actions của repo;
  job lỗi thì GitHub gửi email.

## 2. Deploy làm gì

Theo thứ tự, dừng ngay khi có vấn đề:

1. Commit phải nằm trên `origin/main` (code đã merge); thư mục bot (`path`) phải là bản git; nếu có tệp
   **đã theo dõi** bị sửa tay trên dinomini → `aborted`, không ghi đè.
2. Commit đã deploy rồi, hoặc cũ hơn commit đang chạy (hai lần merge sát nhau) → `noop`.
3. Lấy code bằng `git merge --ff-only --no-overwrite-ignore` từ bản checkout của runner. Tệp không theo dõi hay bị
   `.gitignore` (`.env`, `venv/`, `data/*.db`, session…) **không bao giờ** bị đè; nếu commit mới có tệp trùng tên → `aborted`.
   Tệp mà commit gỡ khỏi git và đưa vào `.gitignore` (vd `git rm --cached config.json`) được giữ lại trên máy.
   Trước khi đổi code, deploy ghi dấu `.git/dinomini-deploy-pending`; job bị hủy giữa chừng thì lần chạy sau
   (kể cả "Re-run") làm tiếp hoặc quay về, không báo `noop` giả.
4. `requirements*.txt` (hoặc tệp khớp `install_when`) đổi → chạy lệnh `install`.
5. Tiến trình pm2 trong tệp khai báo:
   - đang **online** (đọc lại ngay trước khi restart) → `pm2 restart` — giữ nguyên môi trường đã đăng ký
     của tiến trình; đổi `.env` thì tự chạy `pm2 restart <tên> --update-env` trên dinomini;
   - đang tắt/không có và `enable = true` → bật (`pm2 start <tên>` hoặc `cmd` nếu chưa có trong pm2);
   - đang tắt và `enable = false` → **giữ nguyên tắt** (code vẫn được cập nhật).
6. Health check (sau ~20 giây): tiến trình phải online, không tự restart thêm, URL `health` trả 200.
7. Ổn → `pm2 save` nếu có tiến trình mới bật → `deployed`.
   Lỗi ở bước 4–6 → quay code về commit trước, cài lại thư viện cũ nếu cần, restart lại tiến trình đã restart,
   tắt tiến trình vừa bật, **không** `pm2 save` → `rolled_back` (job đỏ). Nếu quay về cũng lỗi → `rollback_failed`: xử lý tay ngay.

Mỗi lần deploy ghi một dòng JSON vào `~/bots/.deploy-log.jsonl` trên dinomini:

```sh
tail -n 5 ~/bots/.deploy-log.jsonl
```

Xem trạng thái tiến trình **an toàn** (chỉ tên, trạng thái, số lần restart — không in token):

```sh
git clone https://github.com/dino-bots/cicd.git ~/cicd   # một lần
cd ~/cicd && git pull -q && /opt/homebrew/bin/python3 -m cicd.pm2 status <tên-pm2> <tên-pm2>
```

> Không chạy `pm2 jlist`/`pm2 describe` trong workflow hay dán output vào chat: chúng có thể chứa secret trong tham số lệnh.

## 3. `deploy/dinomini.toml`

| Khóa | Ý nghĩa |
|---|---|
| `name` | tên hiển thị trong log |
| `path` | thư mục chạy, phải nằm trong `~/bots/` |
| `mode` | `git` (mặc định) hoặc `rsync` (chạy `deploy/deploy_dinomini.sh` của bot — cho bot đã có script deploy riêng) |
| `python` | phiên bản Python cho CI (mặc định `3.11`) |
| `ci_os` | máy CI (mặc định `ubuntu-latest`; `macos-latest` nếu thư viện chỉ cài được trên macOS — tốn phút gấp 10) |
| `install` | lệnh cài thư viện, chạy trong `path` khi `requirements*.txt` đổi (hoặc khi tệp khớp `install_when` đổi) |
| `install_when` | danh sách mẫu đường dẫn trong repo, thay cho mặc định `requirements*.txt` — vd `["bridge/requirements.txt", "web/*"]` (`*` khớp cả thư mục con) để build lại giao diện khi `web/` đổi |
| `[[process]] name` | tên pm2 |
| `[[process]] enable` | `true` = deploy được bật nếu đang tắt |
| `[[process]] cmd` | lệnh chạy (qua `bash -c`, cwd = `path`) — chỉ cần khi tiến trình chưa có trong pm2 |
| `[[process]] health` | URL `http://127.0.0.1:<cổng>/…` phải trả 200 |

**Bật bot qua PR:** đổi `enable = true`. **Tắt hẳn:** đặt `enable = false` qua PR *và* trên dinomini chạy
`pm2 stop <tên> && pm2 save` (để `enable = true` thì lần deploy sau sẽ bật lại).

## 4. Thêm bot mới

1. Chọn cổng và tên pm2 theo `~/bots/AGENTS.md` (mục "Rules for New Projects"), ghi lại vào đó.
2. Tạo repo trong org `dino-bots`, copy `templates/bot/` vào, sửa `deploy/dinomini.toml`.
3. Không cần secret hay cài đặt runner nào: repo trong org tự dùng runner `DinoMini`.
4. Lần đầu trên dinomini (một lần, tay):
   ```sh
   git clone https://github.com/dino-bots/<bot>.git ~/bots/<Bot>
   cd ~/bots/<Bot> && /opt/homebrew/bin/python3.11 -m venv venv && venv/bin/pip install -r requirements.txt
   # tạo .env / secret theo .env.example (không qua git)
   ```
5. Merge PR đầu tiên → deploy bật tiến trình (`enable = true`) và `pm2 save`.

## 5. Runner `DinoMini` (một lần, cho cả org)

Hiện có **một** runner tự host cho cả org: tên `DinoMini`, nhãn `self-hosted, macOS, ARM64, dinomini`, group *Default*,
cài ở `~/actions-runner` trên dinomini, chạy như LaunchAgent `actions.runner.dino-bots.DinoMini` dưới user `dino`.
Job deploy chọn nó qua `runs-on: [self-hosted, macOS, ARM64, dinomini]`. Repo bot mới trong org dùng được ngay, không cần cài gì thêm.

Runner **chỉ hoạt động khi `dino` đã đăng nhập** (giống pm2). dinomini bật FileVault nên không tự đăng nhập: sau khi
khởi động lại phải đăng nhập `dino` thì runner và pm2 mới chạy; job deploy xếp hàng chờ tới lúc đó.

Kiểm tra trên dinomini:

```sh
cd ~/actions-runner && ./svc.sh status
```

Cài lại từ đầu (chỉ khi mất runner):

1. Org → Settings → Actions → Runners → New runner (macOS, ARM64): lấy registration token.
   Gói Free không tạo được runner group riêng, nên dùng group *Default* (org chỉ chứa repo bot và `dinomini-infra`).
2. Trên dinomini:
   ```sh
   mkdir -p ~/actions-runner && cd ~/actions-runner
   # tải và giải nén gói runner theo lệnh GitHub hiển thị ở bước 1
   ./config.sh --url https://github.com/dino-bots --token <token> --name DinoMini --labels dinomini --unattended
   ./svc.sh install && ./svc.sh start
   ```
3. Kiểm: runner "Idle" trong org settings; `./svc.sh status` báo `Started`.

> Runner tự host: ai có quyền ghi vào một repo bot đều có thể viết workflow `runs-on: dinomini` ở nhánh riêng và chạy
> code trên dinomini. Chỉ cấp quyền ghi cho người tin cậy, và không đưa repo lạ vào org.

Runner group *Default* phải **tắt** "Allow public repositories" (mặc định đã tắt): repo `cicd` public không được
chạy job trên dinomini.

Repo `cicd` public nên repo bot private gọi được workflow dùng chung mà không cần token hay cài đặt Access.
