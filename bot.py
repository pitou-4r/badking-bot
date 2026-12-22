import os
import shutil
import time

os.system("pip install --upgrade yt-dlp")
os.system("yt-dlp -U")

# ចម្លង Cookie សម្រាប់ Facebook ពេល Bot ចាប់ផ្តើម
try:
    if os.path.exists("/etc/secrets/cookies.txt"):
        shutil.copy("/etc/secrets/cookies.txt", "/tmp/cookies.txt")
    elif os.path.exists("cookies.txt"):
        shutil.copy("cookies.txt", "/tmp/cookies.txt")
except Exception as e:
    print(f"Cookie copy error: {e}")

import telebot
from telebot import apihelper
from flask import Flask, request
import yt_dlp
import requests

# បង្កើន timeout សម្រាប់ការ upload វីដេអូទៅ Telegram
apihelper.CONNECT_TIMEOUT = 30
apihelper.READ_TIMEOUT = 120

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

RENDER_URL = "https://badking-bot.onrender.com"
WEBHOOK_URL = f"{RENDER_URL}/{TOKEN}"

bot.remove_webhook()
bot.set_webhook(url=WEBHOOK_URL)

CUSTOM_CHECK_EMOJI_ID = "5368324170671202286"
CHECK_EMOJI = f'<tg-emoji emoji-id="{CUSTOM_CHECK_EMOJI_ID}">✅</tg-emoji>'

temp_music_storage = {}
last_bot_messages = {}


def download_file_stream(url, out_path, headers, timeout=60):
    with requests.get(url, headers=headers, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)


def send_video_with_retry(chat_id, video_path, fallback_url, caption, reply_markup=None, retries=2):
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
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                    timeout=180,
                )
        except Exception as e:
            last_err = e
            time.sleep(2 * (attempt + 1))

    # Fallback: សាកផ្ញើតាម URL ផ្ទាល់ បើ upload ពី Render នៅតែ timeout
    if fallback_url:
        return bot.send_video(
            chat_id,
            fallback_url,
            supports_streaming=True,
            width=720,
            height=1280,
            caption=caption,
            parse_mode="HTML",
            reply_markup=reply_markup,
            timeout=120,
        )
    raise last_err


@app.route("/")
def index():
    return "Bot is running!"


@app.route(f"/{TOKEN}", methods=["POST"])
def webhook():
    if request.headers.get("content-type") == "application/json":
        json_string = request.get_data().decode("utf-8")
        update = telebot.types.Update.de_json(json_string)
        bot.process_new_updates([update])
        return "", 200
    else:
        return "Forbidden", 403


@bot.callback_query_handler(func=lambda call: call.data == "get_music")
def callback_query(call):
    try:
        msg_id = call.message.message_id
        chat_id = call.message.chat.id

        if msg_id in temp_music_storage:
            music_url = temp_music_storage[msg_id]

            bot.answer_callback_query(call.id, "🎵 កំពុងទាញយក MP3...")

            headers = {"User-Agent": "Mozilla/5.0"}
            download_file_stream(music_url, "music.mp3", headers, timeout=60)

            try:
                bot.delete_message(chat_id, msg_id)
            except Exception:
                pass

            with open("music.mp3", "rb") as audio:
                bot.send_audio(
                    chat_id,
                    audio,
                    caption=(
                        f"{CHECK_EMOJI} តន្ត្រី TikTok មកហើយ!\n\n"
                        "Downloaded via: @badking_downloader_bot"
                    ),
                    parse_mode="HTML",
                    title="TikTok Audio",
                    timeout=120,
                )

            if os.path.exists("music.mp3"):
                os.remove("music.mp3")

            del temp_music_storage[msg_id]
        else:
            bot.answer_callback_query(
                call.id, "❌ រកមិនឃើញតន្ត្រីសម្រាប់វីដេអូនេះទេ!", show_alert=True
            )
    except Exception as e:
        bot.answer_callback_query(call.id, f"❌ មានបញ្ហា: {str(e)}", show_alert=True)


@bot.message_handler(func=lambda message: True)
def handle_message(message):
    text = message.text or ""
    chat_id = message.chat.id

    if (
        "tiktok.com" in text
        or "vt.tiktok.com" in text
        or "facebook.com" in text
        or "fb.watch" in text
    ):
        if chat_id in last_bot_messages:
            old_msg_id = last_bot_messages[chat_id]
            try:
                bot.edit_message_reply_markup(chat_id, old_msg_id, reply_markup=None)
            except Exception:
                pass

        sent_msg = bot.reply_to(
            message, "⏳ កំពុងទាញយក... សូមរង់ចាំបន្តិច!"
        )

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
                api_res = requests.get(
                    f"https://www.tikwm.com/api/?url={target_url}",
                    headers=headers,
                    timeout=30,
                ).json()

                if "data" in api_res and api_res["data"]:
                    data = api_res["data"]

                    # ករណីជារូបភាព TikTok (Photo Slides)
                    if "images" in data and data["images"]:
                        image_urls = data["images"]
                        bot.edit_message_text(
                            "📸 កំពុងទាញយករូបភាព TikTok...",
                            chat_id,
                            sent_msg.message_id,
                        )

                        media_group = []
                        downloaded_files = []

                        for i, img_url in enumerate(image_urls[:10]):
                            file_name = f"temp_img_{i}.jpg"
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
                                            parse_mode="HTML",
                                        )
                                    )
                                else:
                                    media_group.append(
                                        telebot.types.InputMediaPhoto(photo_bytes)
                                    )

                        bot.send_media_group(chat_id, media_group, timeout=120)

                        for f in downloaded_files:
                            if os.path.exists(f):
                                os.remove(f)

                        bot.delete_message(chat_id, sent_msg.message_id)
                        return

                    # ករណីជាវីដេអូ TikTok
                    elif "play" in data:
                        video_download_url = data.get("play") or data.get("hdplay")
                        music_url = data.get("music", "")

                        download_file_stream(
                            video_download_url, "tiktok_video.mp4", headers, timeout=90
                        )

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
                            "tiktok_video.mp4",
                            video_download_url,
                            caption,
                            reply_markup=markup,
                        )

                        temp_music_storage[sent_video.message_id] = music_url
                        last_bot_messages[chat_id] = sent_video.message_id

                        if os.path.exists("tiktok_video.mp4"):
                            os.remove("tiktok_video.mp4")

                        bot.delete_message(chat_id, sent_msg.message_id)
                        return

            # ២. ករណី Facebook Video / Reels
            elif "facebook.com" in target_url or "fb.watch" in target_url:
                cookie_file_path = (
                    "/tmp/cookies.txt" if os.path.exists("/tmp/cookies.txt") else None
                )

                ydl_opts_video = {
                    "format": "best[filesize<45M][height<=480]/best[filesize<45M]/best[height<=720]/best",
                    "outtmpl": "video.mp4",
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
                sent_video = send_video_with_retry(
                    chat_id,
                    "video.mp4",
                    None,
                    caption,
                )

                last_bot_messages[chat_id] = sent_video.message_id

                if os.path.exists("video.mp4"):
                    os.remove("video.mp4")

                bot.delete_message(chat_id, sent_msg.message_id)

        except Exception as e:
            for tmp in ("tiktok_video.mp4", "video.mp4", "music.mp3"):
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass
            bot.edit_message_text(
                f"❌ មានបញ្ហា: {str(e)}", chat_id, sent_msg.message_id
            )
    else:
        bot.reply_to(
            message,
            "📌 សូមផ្ញើ Link TikTok ឬ Link Facebook (Video/Reels) មកទីនេះ!",
        )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
