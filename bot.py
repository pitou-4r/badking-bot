import os
import shutil
import threading
import time

try:
    if os.path.exists("/etc/secrets/cookies.txt"):
        shutil.copy("/etc/secrets/cookies.txt", "/tmp/cookies.txt")
    elif os.path.exists("cookies.txt"):
        shutil.copy("cookies.txt", "/tmp/cookies.txt")
except Exception as e:
    print(f"Cookie copy error: {e}", flush=True)

import telebot
from telebot import apihelper
from flask import Flask, request
import yt_dlp
import requests

apihelper.CONNECT_TIMEOUT = 30
apihelper.READ_TIMEOUT = 120

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("Missing TELEGRAM_BOT_TOKEN")

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

RENDER_URL = os.getenv(
    "RENDER_EXTERNAL_URL", "https://badking-bot.onrender.com"
).rstrip("/")
WEBHOOK_URL = f"{RENDER_URL}/{TOKEN}"

CHECK_EMOJI = "✅"

temp_music_storage = {}
last_bot_messages = {}
active_jobs = set()
jobs_lock = threading.Lock()


def ensure_webhook():
    try:
        info = bot.get_webhook_info()
        print(
            f"Webhook info: url={info.url} pending={info.pending_update_count} last_err={info.last_error_message}",
            flush=True,
        )
        if info.url != WEBHOOK_URL:
            bot.set_webhook(url=WEBHOOK_URL, drop_pending_updates=False)
            print(f"Webhook set to {WEBHOOK_URL}", flush=True)
    except Exception as e:
        print(f"Webhook init error: {e}", flush=True)


def download_file_stream(url, out_path, headers, timeout=60):
    with requests.get(url, headers=headers, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)


def send_video_with_retry(
    chat_id, video_path, fallback_url, caption, reply_markup=None, retries=2
):
    last_err = None
    for attempt in range(retries + 1):
        try:
            with open(video_path, "rb") as video:
                return bot.send_video(
                    chat_id,
                    video,
                    supports_streaming=True,
                    width=720,
                    height=1280,
                    caption=caption,
                    reply_markup=reply_markup,
                    timeout=180,
                )
        except Exception as e:
            last_err = e
            print(f"send_video retry {attempt + 1} error: {e}", flush=True)
            time.sleep(2 * (attempt + 1))

    if fallback_url:
        return bot.send_video(
            chat_id,
            fallback_url,
            supports_streaming=True,
            width=720,
            height=1280,
            caption=caption,
            reply_markup=reply_markup,
            timeout=120,
        )
    raise last_err


@app.route("/")
def index():
    return "Bot is running!", 200


@app.route("/health")
def health():
    return {"status": "ok", "active_jobs": len(active_jobs)}, 200


@app.route("/setwebhook")
def set_webhook_route():
    try:
        ok = bot.set_webhook(url=WEBHOOK_URL)
        return f"Webhook set={ok}: {WEBHOOK_URL}", 200
    except Exception as e:
        return f"Error: {e}", 500


@app.route(f"/{TOKEN}", methods=["POST"])
def webhook():
    if request.headers.get("content-type") == "application/json":
        raw = request.get_data().decode("utf-8")
        print("Webhook POST received", flush=True)

        def _process():
            try:
                update = telebot.types.Update.de_json(raw)
                bot.process_new_updates([update])
            except Exception as e:
                print(f"Update process error: {e}", flush=True)

        threading.Thread(target=_process, daemon=True).start()
        return "", 200
    return "Forbidden", 403


@bot.callback_query_handler(func=lambda call: call.data == "get_music")
def callback_query(call):
    msg_id = call.message.message_id
    chat_id = call.message.chat.id
    mp3_path = f"music_{chat_id}_{msg_id}.mp3"

    try:
        if msg_id in temp_music_storage:
            music_url = temp_music_storage[msg_id]
            bot.answer_callback_query(call.id, "🎵 កំពុងទាញយក MP3...")

            headers = {"User-Agent": "Mozilla/5.0"}
            download_file_stream(music_url, mp3_path, headers, timeout=60)

            try:
                bot.delete_message(chat_id, msg_id)
            except Exception:
                pass

            with open(mp3_path, "rb") as audio:
                bot.send_audio(
                    chat_id,
                    audio,
                    caption=(
                        f"{CHECK_EMOJI} តន្ត្រី TikTok មកហើយ!\n\n"
                        "Downloaded via: @badking_downloader_bot"
                    ),
                    title="TikTok Audio",
                    timeout=120,
                )

            temp_music_storage.pop(msg_id, None)
        else:
            bot.answer_callback_query(
                call.id, "❌ រកមិនឃើញតន្ត្រីសម្រាប់វីដេអូនេះទេ!", show_alert=True
            )
    except Exception as e:
        print(f"Callback error: {e}", flush=True)
        try:
            bot.answer_callback_query(call.id, f"❌ មានបញ្ហា: {str(e)}", show_alert=True)
        except Exception:
            pass
    finally:
        if os.path.exists(mp3_path):
            try:
                os.remove(mp3_path)
            except Exception:
                pass


@bot.message_handler(func=lambda message: True)
def handle_message(message):
    text = (message.text or "").strip()
    chat_id = message.chat.id

    if (
        "tiktok.com" in text
        or "vt.tiktok.com" in text
        or "facebook.com" in text
        or "fb.watch" in text
    ):
        job_key = (chat_id, text)
        with jobs_lock:
            if job_key in active_jobs:
                print(f"Skip duplicate job: {job_key}", flush=True)
                return
            active_jobs.add(job_key)

        if chat_id in last_bot_messages:
            old_msg_id = last_bot_messages[chat_id]
            try:
                bot.edit_message_reply_markup(chat_id, old_msg_id, reply_markup=None)
            except Exception:
                pass

        sent_msg = None
        try:
            sent_msg = bot.reply_to(message, "⏳ កំពុងទាញយក... សូមរង់ចាំបន្តិច!")
        except Exception as e:
            print(f"reply_to error: {e}", flush=True)

        vid_path = f"tiktok_{chat_id}_{message.message_id}.mp4"
        fb_path = f"fb_{chat_id}_{message.message_id}.mp4"
        downloaded_files = []

        try:
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                )
            }

            target_url = text

            # ១. ករណីជា Link TikTok
            if "tiktok.com" in target_url or "vt.tiktok.com" in target_url:
                data = {}
                try:
                    resp = requests.get(
                        "https://www.tikwm.com/api/",
                        params={"url": target_url},
                        headers=headers,
                        timeout=25,
                    )
                    resp.raise_for_status()
                    data = (resp.json() or {}).get("data") or {}
                except Exception as e:
                    print(f"tikwm error: {e}", flush=True)

                # Photo Slides
                if data.get("images"):
                    image_urls = data["images"]
                    if sent_msg:
                        try:
                            bot.edit_message_text(
                                "📸 កំពុងទាញយករូបភាព TikTok...",
                                chat_id,
                                sent_msg.message_id,
                            )
                        except Exception:
                            pass

                    media_group = []
                    for i, img_url in enumerate(image_urls[:10]):
                        file_name = f"temp_img_{chat_id}_{message.message_id}_{i}.jpg"
                        download_file_stream(img_url, file_name, headers, timeout=30)
                        downloaded_files.append(file_name)

                        with open(file_name, "rb") as photo:
                            photo_bytes = photo.read()
                            if i == 0:
                                media_group.append(
                                    telebot.types.InputMediaPhoto(
                                        photo_bytes,
                                        caption=(
                                            f"{CHECK_EMOJI} រូបភាព TikTok មកហើយ!\n\n"
                                            "Downloaded via: @badking_downloader_bot"
                                        ),
                                    )
                                )
                            else:
                                media_group.append(
                                    telebot.types.InputMediaPhoto(photo_bytes)
                                )

                    bot.send_media_group(chat_id, media_group, timeout=120)

                    if sent_msg:
                        try:
                            bot.delete_message(chat_id, sent_msg.message_id)
                        except Exception:
                            pass
                    return

                # Video via tikwm
                video_download_url = data.get("play") or data.get("hdplay")
                music_url = data.get("music", "")

                if video_download_url:
                    download_file_stream(
                        video_download_url, vid_path, headers, timeout=90
                    )
                else:
                    # Fallback via yt-dlp
                    ydl_opts_tiktok = {
                        "format": "best[filesize<45M]/best",
                        "outtmpl": vid_path,
                        "quiet": True,
                        "nocheckcertificate": True,
                        "http_headers": headers,
                    }
                    with yt_dlp.YoutubeDL(ydl_opts_tiktok) as ydl:
                        ydl.download([target_url])

                markup = None
                if music_url:
                    markup = telebot.types.InlineKeyboardMarkup()
                    markup.add(
                        telebot.types.InlineKeyboardButton(
                            "🎵 Open Music", callback_data="get_music"
                        )
                    )

                caption = (
                    f"{CHECK_EMOJI} វីដេអូ TikTok មកហើយ!\n\n"
                    "Downloaded via: @badking_downloader_bot"
                )
                sent_video = send_video_with_retry(
                    chat_id,
                    vid_path,
                    video_download_url,
                    caption,
                    reply_markup=markup,
                )

                temp_music_storage[sent_video.message_id] = music_url
                last_bot_messages[chat_id] = sent_video.message_id

                if sent_msg:
                    try:
                        bot.delete_message(chat_id, sent_msg.message_id)
                    except Exception:
                        pass
                return

            # ២. ករណី Facebook Video / Reels
            elif "facebook.com" in target_url or "fb.watch" in target_url:
                cookie_file_path = (
                    "/tmp/cookies.txt" if os.path.exists("/tmp/cookies.txt") else None
                )

                ydl_opts_video = {
                    "format": "best[filesize<45M][height<=480]/best[filesize<45M]/best[height<=720]/best",
                    "outtmpl": fb_path,
                    "quiet": True,
                    "nocheckcertificate": True,
                    "cookiefile": cookie_file_path,
                    "http_headers": headers,
                }
                with yt_dlp.YoutubeDL(ydl_opts_video) as ydl:
                    ydl.download([target_url])

                caption = (
                    f"{CHECK_EMOJI} វីដេអូ Facebook មកហើយ!\n\n"
                    "Downloaded via: @badking_downloader_bot"
                )
                sent_video = send_video_with_retry(chat_id, fb_path, None, caption)
                last_bot_messages[chat_id] = sent_video.message_id

                if sent_msg:
                    try:
                        bot.delete_message(chat_id, sent_msg.message_id)
                    except Exception:
                        pass

        except Exception as e:
            print(f"handle_message error: {e}", flush=True)
            err_text = f"❌ មានបញ្ហា: {str(e)}"
            try:
                if sent_msg:
                    bot.edit_message_text(err_text, chat_id, sent_msg.message_id)
                else:
                    bot.send_message(chat_id, err_text)
            except Exception:
                pass
        finally:
            for tmp in [vid_path, fb_path, *downloaded_files]:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass
            with jobs_lock:
                active_jobs.discard(job_key)
    else:
        bot.reply_to(
            message,
            "📌 សូមផ្ញើ Link TikTok ឬ Link Facebook (Video/Reels) មកទីនេះ!",
        )


threading.Thread(target=ensure_webhook, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
