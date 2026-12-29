# PAI — trí nhớ riêng cho trợ lý AI của bạn

> **Bản 0.38.0 (12/2026).** Phần mềm dùng tiếng Anh; bạn vẫn giao việc bằng tiếng Việt được.
>
> 1. **Tải và cài, cách ngắn:** mở menu Start, gõ `PowerShell`, bấm Enter, dán dòng này rồi bấm Enter: `irm https://raw.githubusercontent.com/tantanpq/PAI/main/get.ps1 | iex`. Cách này không có tệp tải về nào để Windows chặn. **Hoặc làm bằng tay:** tải `PAI-0.38.0.zip` ở trang [Releases](https://github.com/tantanpq/PAI/releases), giải nén, bấm đúp **Install PAI**. Đang dùng bản cũ thì cũng làm y vậy; ghi chú và cuộc chat cũ vẫn còn.
>    Nếu Windows chặn, chỉ đi tiếp khi tệp zip lấy từ trang Releases ở trên. "Windows protected your PC": chọn **More info**, rồi **Run anyway**. "Smart App Control blocked" (một số máy Windows 11) thì không có nút đó: xóa thư mục vừa giải nén, bấm chuột phải vào tệp zip, chọn **Properties**, đánh dấu **Unblock**, bấm **OK** rồi giải nén lại. Đừng tắt Smart App Control. Mới thử trên máy thử nghiệm có quy tắc chặn mẫu của Windows, chưa thử trên máy có Smart App Control thật; bộ Claude có thể bị chặn ở đó, Codex thì chạy được.
> 2. **Trả lời hai câu:** AI nào sẽ làm việc (Codex theo gói ChatGPT, Grok theo gói Grok, hoặc Claude bằng API key của bạn), và PAI được làm tới đâu. Codex cần ChatGPT Plus trở lên; Grok cần tài khoản Grok. Hai AI này không tốn tiền cho từng việc; Claude thì có, và gói Claude Pro hay Max không dùng được ở đây.
> 3. **Giao việc trong TOM:** trang chat tự mở, có sẵn vài việc mẫu để bấm. Thử trước: để vài hóa đơn trong thư mục Downloads rồi bấm việc đầu tiên. Lần sau bấm biểu tượng TOM trên màn hình. Xem lại kết quả trước khi gửi, đăng hay trả tiền.
> 4. **Có gì hỏng:** gõ `pai report` trong cửa sổ lệnh mới, hoặc bấm **Something went wrong?** ở cuối trang TOM. Bạn xem trước toàn bộ nội dung; trong đó không có ghi chú, cuộc chat hay tên tệp của bạn.
>
> Hướng dẫn đầy đủ: [bản tiếng Anh](README.en.md). Phần dưới viết từ bản 0.3.1 và chỉ nói về phần trí nhớ.

PAI giữ những điều bạn muốn trợ lý AI nhớ: các sự thật, quyết định và việc đang làm. Mọi thứ nằm **trên máy của bạn**. PAI không có máy chủ trên mạng, không cần tài khoản, không tự gửi dữ liệu đi đâu. Chỉ những tệp bạn tự tải lên ChatGPT hay Claude mới rời khỏi máy, cùng những gì bạn cho AI agent đọc nếu bạn bật `pai link` (mục 5, mặc định tắt).

## 1. Cài đặt (khoảng 5 phút, không cần quyền admin)
**Cách nhanh:** giải nén `PAI-x.y.z.zip`, mở thư mục `PAI`, bấm đúp **Install PAI**. Nếu máy chưa có Python, nó hỏi rồi cài giúp, sau đó tự thiết lập và kiểm tra. Nếu Windows cảnh báo, chọn **More info** rồi **Run anyway**, chỉ khi bạn nhận tệp từ người mình tin.

**Cách tự làm:**
1. Cài Python 3.10 trở lên từ https://www.python.org/downloads/. Khi cài, nhớ tick **"Add python.exe to PATH"**.
2. Tải tệp `PAI-x.y.z.zip` mới nhất ở trang [Releases](https://github.com/tantanpq/PAI/releases), rồi giải nén, ví dụ ra màn hình Desktop.
3. Mở thư mục `PAI` vừa giải nén. Bấm chuột phải vào chỗ trống, chọn **Open in Terminal** (hoặc mở PowerShell trong thư mục đó), rồi gõ:
   ```
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```
4. Đóng cửa sổ Terminal và mở lại một cửa sổ mới, rồi gõ:
   ```
   pai init
   pai doctor
   ```
   Nếu `pai doctor` báo toàn `[OK]` là xong. Một dòng `[WARN] time zones` cũng không sao.

Muốn PAI tự làm mới tệp PAI Lite mỗi đêm thì cài bằng `install.ps1 -NightlyTask`. Tác vụ này chạy ẩn, chạy dưới tên bạn và chỉ đụng tới thư mục PAI của bạn. Không thêm tuỳ chọn này thì PAI không tạo tác vụ nào.

## 2. Ghi điều cần nhớ
```
pai add "Nhà" "Wifi nhà đổi mật khẩu vào 01/12."
pai add "Du lịch" "Chốt: đi Đà Lạt tuần đầu tháng 3." --decision
pai replace C-0002 "Chốt: dời sang tuần thứ hai tháng 3."
```
**Khi AI ghi thay bạn.** Dòng bạn tự gõ trong terminal là lời của bạn. Dòng do ứng dụng AI ghi qua `pai add` được giữ riêng: trợ lý không đọc lại chúng cho tới khi bạn duyệt. Xem bằng `pai pending notes`, duyệt bằng `pai pending approve C-0005`. AI không thể thay lời bạn đã nói, không tự chốt quyết định, không tự đặt quy tắc. Nội dung lấy từ web hay email luôn phải chờ bạn:

```
pai pending                    # xem những gì đang chờ
pai pending approve Q-0001     # hoặc: reject
```

**Dọn dẹp.** `pai lint` liệt kê chỗ mâu thuẫn, điều đã cũ và mã trỏ sai; lệnh này không sửa gì. `pai forget C-0001 --purge --yes` xoá hẳn câu chữ và báo nếu còn tệp nào chứa nó (không gồm bản sao lưu và tệp bạn đã tải lên ứng dụng chat).

**Quy tắc.** `pai rule add "Báo cáo viết ngắn"` đặt một quy tắc lâu dài. Nếu bạn bật `pai capture on`, PAI giữ lại câu bạn gõ (chỉ trên máy này, 90 ngày, đã bỏ mật khẩu) và đề xuất quy tắc khi bạn nhắc cùng một ý ở 3 phiên. Bạn ký bằng `pai rule confirm R-0001`. Tính năng này tắt cho tới khi bạn bật.

Mỗi dòng ghi vào có một mã như `C-0001`. Khi bạn `replace`, bản cũ vẫn được giữ lại và đánh dấu là đã bị thay. Nhờ vậy trợ lý biết đâu là bản hiện hành, đâu là lịch sử.

Đừng ghi mật khẩu, mã OTP hay số thẻ vào PAI.

## 3. Lấy lại từ lịch sử chat cũ (tuỳ chọn, làm trên máy)
1. Tải bản xuất dữ liệu (export) từ ChatGPT: Settings → Data controls → Export. Với Claude: Settings → Privacy → Export data. Bạn sẽ nhận một tệp .zip.
2. Gõ:
   ```
   pai chats import $env:USERPROFILE\Downloads\export.zip
   ```
3. Mở tệp `%USERPROFILE%\.pai\inbox\chats.md`. Đây là danh sách các cuộc chat, kèm câu hỏi đầu tiên của mỗi cuộc. Thấy điều gì đáng nhớ thì tự `pai add`. PAI không tự biến chat thành dữ liệu, và danh sách này không bao giờ được gửi đi.

## 4. Dùng với ChatGPT hoặc Claude (PAI Lite)
```
pai lite export --out $env:USERPROFILE\Desktop\PAI-Lite
```
Lệnh này tạo bốn tệp trong thư mục `PAI-Lite`:
- `PROJECT_INSTRUCTIONS.txt`: dán vào phần Instructions của Project;
- `START.md` và `PAI_CONTEXT.md`: tải lên Project;
- `SELF_CHECK.md`: **giữ lại trên máy**. Đây là 5 câu hỏi kèm đáp án để bạn kiểm tra trợ lý trả lời đúng hay chưa.

Làm như sau:
1. Tạo một Project riêng trong ChatGPT hoặc Claude, không chia sẻ cho ai.
2. Dán `PROJECT_INSTRUCTIONS.txt` vào phần Instructions.
3. Tải lên `START.md` và `PAI_CONTEXT.md`.
4. Hỏi lần lượt 5 câu trong `SELF_CHECK.md`. Đạt khi trả lời đúng cả 5 câu, kèm mã [ID].

Mỗi khi bạn ghi thêm điều mới, chạy lại lệnh export (hoặc để tác vụ mỗi đêm làm, tệp nằm ở `%USERPROFILE%\.pai\lite\latest`). Sau đó thay `PAI_CONTEXT.md` cũ trong Project bằng bản mới. Đừng để hai bản cùng lúc.

## 5. Cho AI agent làm việc trên máy này (tuỳ chọn, thử nghiệm)
Phần này còn mới, chưa thử trên nhiều máy. Hãy bắt đầu ở mức 1 hoặc 3, và báo cho chúng tôi biết chỗ nào hỏng.

Dành cho agent chạy ở máy khác, có MCP hay không đều được. Khi bạn chưa làm bước này thì không có gì được mở:
```
pai link
```
Lệnh này hỏi vài câu rồi đưa bạn một đoạn chữ ngắn. Dán đoạn đó vào khung chat của agent. Agent chạy hai dòng trên máy của nó là nối xong.

| Mức | Agent làm được gì |
|---|---|
| 1 look (xem) | liệt kê, tìm và đọc tệp trong thư mục bạn chọn |
| 2 work (làm) | mức 1, thêm ghi tệp trong đó (PAI giữ lại bản cũ) |
| 3 ask (hỏi) | mức 2, thêm chạy lệnh, chụp màn hình và dùng pai-cp. **Lần nào cũng chờ bạn đồng ý** trong cửa sổ hiện trên màn hình |
| 4 full (toàn quyền) | làm tất cả, không hỏi. Tự hết sau 8 giờ |

```
pai link                      ai đang nối, ở mức nào
pai link level mybot look      đổi mức, có tác dụng ngay
pai link revoke mybot          ngắt agent đó, việc đang chạy cũng dừng
pai link off                  ngắt tất cả. Bật lại: pai link on
pai link log                  agent đã xin gì, đã làm gì
```
**Agent tới máy bạn bằng đường nào:** qua mạng Tailscale riêng của bạn (dễ nhất), qua kết nối SSH do máy bạn gọi sang máy của agent, hoặc qua SSH của máy bạn với một key chỉ dùng được cho việc này. Bản thân PAI không bao giờ mở cổng ra mạng.

**Nên biết**
- Ở mức 3, khi bạn đồng ý một lệnh thì lệnh đó chạy bằng quyền của bạn và chạm được mọi thứ bạn chạm được. Hãy đọc trước. Mức 4 cũng vậy với mọi lệnh: chỉ dùng cho agent bạn thật sự tin.
- Ở mức 2, agent sửa được cả script trong thư mục đó. Đừng chọn thư mục có chương trình bạn hay chạy mà không xem lại.
- Tệp thường chứa mật khẩu hay key (`.env`, `id_rsa`...) luôn đóng khi dưới mức 4. Agent chỉ đọc trí nhớ PAI khi bạn cho phép: `pai link memory mybot on`.
- Sau khi khởi động lại máy, gõ `pai link on`, hoặc cho chạy cùng Windows: `pai link autostart on`. Sau `pai update`, gõ `pai link on` một lần.
- Bạn có pai-cp? `pai link cp THƯ_MỤC` để agent ở mức 3 và 4 dùng được.

## Góp ý và cập nhật
- Thấy PAI trả lời sai hoặc thiếu: `pai feedback "điều bạn muốn nói"`. Có thể thêm `--kind good|bug|idea`. Góp ý chỉ lưu trên máy bạn.
- Khi bạn sửa một điều PAI đã nhớ bằng `pai replace`, PAI tự ghi lại là một lần sửa để rút kinh nghiệm.
- Muốn gửi góp ý cho người đưa bạn PAI: `pai feedback export gop-y.json --all` (hoặc `--ids F-0001,F-0002`). File này chỉ chứa góp ý bạn chọn và kết quả OK/FAIL của doctor, không có nội dung bạn đã ghi. Gửi hay không là do bạn.
- Có bản mới: `pai update check PAI-x.y.z.zip`, rồi `pai update apply PAI-x.y.z.zip`. Nếu bản mới làm `pai doctor` báo lỗi mới, PAI tự quay về bản cũ. Muốn tự quay lại: `pai update rollback`. Dữ liệu của bạn không bị đụng tới.

## 6. Gỡ cài đặt
```
powershell -ExecutionPolicy Bypass -File $env:LOCALAPPDATA\PAI\uninstall.ps1
```
Lệnh này ngắt mọi agent, gỡ chương trình, tác vụ mỗi đêm và mục PATH. **Dữ liệu của bạn** trong `%USERPROFILE%\.pai` vẫn được giữ. Muốn xoá hẳn thì bạn tự xoá thư mục đó.

## Khi có lỗi
Chạy `pai doctor` rồi gửi những dòng báo `[FAIL]` cho người đã đưa bạn PAI. Những dòng này không chứa nội dung bạn đã ghi.
