import io
import logging
import os
import traceback
import fitz  # PyMuPDF
from PIL import Image, ImageOps
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("flbot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "9221103503:AAHsUtwx7t4QaLVUnGKTrbgKdNVgINCwiUs")


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Insert", callback_data="action_insert"),
                InlineKeyboardButton("Convert", callback_data="action_convert"),
                InlineKeyboardButton("Size", callback_data="action_size"),
            ]
        ]
    )


def image_convert_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("JPG", callback_data="fmt_jpg"),
                InlineKeyboardButton("PNG", callback_data="fmt_png"),
                InlineKeyboardButton("PDF", callback_data="fmt_pdf"),
            ],
            [InlineKeyboardButton("Back", callback_data="action_back")],
        ]
    )


def pdf_convert_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("JPG", callback_data="fmt_jpg"),
                InlineKeyboardButton("PNG", callback_data="fmt_png"),
            ],
            [InlineKeyboardButton("Back", callback_data="action_back")],
        ]
    )


def size_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("100 KB", callback_data="sz_100"),
                InlineKeyboardButton("200 KB", callback_data="sz_200"),
                InlineKeyboardButton("500 KB", callback_data="sz_500"),
            ],
            [InlineKeyboardButton("Custom KB Type Karo", callback_data="sz_custom")],
            [InlineKeyboardButton("Back", callback_data="action_back")],
        ]
    )


def is_pdf(file_bytes: bytes, filename: str) -> bool:
    return filename.lower().endswith(".pdf") or file_bytes.startswith(b"%PDF")


def open_clean_image(raw_bytes: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img)
    img.load()
    return img


def convert_image_bytes(raw_bytes: bytes, target_fmt: str, target_kb: int | None = None) -> bytes:
    img = open_clean_image(raw_bytes)
    fmt = target_fmt.upper()
    if fmt == "JPG":
        fmt = "JPEG"

    if fmt == "PDF":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PDF", resolution=150.0)
        return buf.getvalue()

    if fmt == "JPEG" and img.mode not in ("RGB", "L"):
        if "A" in img.getbands():
            bg = Image.new("RGB", img.size, (255, 255, 255))
            alpha = img.getchannel("A")
            bg.paste(img.convert("RGB"), mask=alpha)
            img = bg
        else:
            img = img.convert("RGB")

    if target_kb is None:
        buf = io.BytesIO()
        save_kwargs = {"format": fmt}
        if fmt == "JPEG":
            save_kwargs["quality"] = 85
            save_kwargs["optimize"] = True
        elif fmt == "PNG":
            save_kwargs["optimize"] = True
        img.save(buf, **save_kwargs)
        return buf.getvalue()

    target_bytes = max(target_kb * 1024, 1024)

    if fmt == "JPEG":
        quality = 90
        best = b""
        work_img = img.copy()
        while quality >= 5:
            buf = io.BytesIO()
            work_img.save(buf, format="JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            best = data
            if len(data) <= target_bytes:
                return data
            quality -= 5

        scale = 0.85
        while len(best) > target_bytes and min(work_img.size) > 100:
            new_w = max(int(work_img.width * scale), 50)
            new_h = max(int(work_img.height * scale), 50)
            work_img = work_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            work_img.save(buf, format="JPEG", quality=70, optimize=True)
            best = buf.getvalue()
            if len(best) <= target_bytes:
                return best
        return best

    buf = io.BytesIO()
    img.save(buf, format=fmt, optimize=True)
    data = buf.getvalue()
    work_img = img.copy()
    scale = 0.85
    while len(data) > target_bytes and min(work_img.size) > 100:
        new_w = max(int(work_img.width * scale), 50)
        new_h = max(int(work_img.height * scale), 50)
        work_img = work_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        work_img.save(buf, format=fmt, optimize=True)
        data = buf.getvalue()
    return data


def convert_pdf_to_images(pdf_bytes: bytes, target_fmt: str) -> list[bytes]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    fmt = "JPEG" if target_fmt.lower() in ("jpg", "jpeg") else "PNG"
    results = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=150)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            buf = io.BytesIO()
            if fmt == "JPEG":
                img.save(buf, format="JPEG", quality=85, optimize=True)
            else:
                img.save(buf, format="PNG", optimize=True)
            results.append(buf.getvalue())
    finally:
        doc.close()
    return results


async def safe_edit_text(query, text: str, reply_markup=None):
    try:
        await query.edit_message_text(text=text, reply_markup=reply_markup)
    except BadRequest as e:
        if "Message is not modified" in str(e):
            return
        await query.message.reply_text(text=text, reply_markup=reply_markup)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "Step 1: 'Insert' dabao, fir file/photo bhejo.\n"
        "Step 2: 'Convert' dabakar format chuno.\n"
        "Step 3: 'Size' dabakar size set karo.",
        reply_markup=main_menu_keyboard(),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("waiting_custom_size"):
        text = (update.message.text or "").strip()
        if text.isdigit() and int(text) > 0:
            kb = int(text)
            context.user_data["waiting_custom_size"] = False
            context.user_data["target_kb"] = kb
            await apply_size_and_send(update.message, context, kb)
        else:
            await update.message.reply_text("Sirf valid number likho (jaise 150 ya 350).")


async def handle_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not context.user_data.get("waiting_file"):
        await msg.reply_text(
            "Pehle 'Insert' button dabao, uske baad file bhejo.",
            reply_markup=main_menu_keyboard(),
        )
        return

    try:
        if msg.photo:
            tg_file = await msg.photo[-1].get_file()
            raw_bytes = bytes(await tg_file.download_as_bytearray())
            fname = "photo.jpg"
        elif msg.document:
            tg_file = await msg.document.get_file()
            raw_bytes = bytes(await tg_file.download_as_bytearray())
            fname = msg.document.file_name or "file"
        else:
            return

        if not raw_bytes:
            await msg.reply_text("File khali hai, dobara bhejo.", reply_markup=main_menu_keyboard())
            return

        context.user_data["waiting_file"] = False
        context.user_data["source_bytes"] = raw_bytes
        context.user_data["source_name"] = fname
        context.user_data["converted_bytes"] = None
        context.user_data["converted_fmt"] = None

        await msg.reply_text(
            f"File insert ho gayi ({fname}). Ab 'Convert' dabao aur format chuno:",
            reply_markup=main_menu_keyboard(),
        )
    except Exception as e:
        logger.error("handle_file error: %s\n%s", e, traceback.format_exc())
        await msg.reply_text(f"File load karte waqt error aaya: {e}", reply_markup=main_menu_keyboard())


async def apply_size_and_send(target_msg, context: ContextTypes.DEFAULT_TYPE, kb: int):
    try:
        conv_bytes = context.user_data.get("converted_bytes")
        conv_fmt = context.user_data.get("converted_fmt")
        src_bytes = context.user_data.get("source_bytes")
        src_name = context.user_data.get("source_name", "file")

        if conv_bytes and conv_fmt:
            if conv_fmt == "pdf":
                await target_msg.reply_text(
                    "PDF ke liye direct KB compression abhi supported nahi hai; JPG ya PNG chuno.",
                    reply_markup=main_menu_keyboard(),
                )
                return
            base_img_bytes = src_bytes if (src_bytes and not is_pdf(src_bytes, src_name)) else conv_bytes
            sized_bytes = convert_image_bytes(base_img_bytes, conv_fmt, kb)
            ext = "jpg" if conv_fmt == "jpg" else "png"
            bio = io.BytesIO(sized_bytes)
            bio.name = f"final_{kb}kb.{ext}"
            await target_msg.reply_document(
                document=bio,
                caption=f"Format: {ext.upper()} | Actual Size: ~{len(sized_bytes) // 1024} KB (Target: {kb} KB)",
                reply_markup=main_menu_keyboard(),
            )
            return

        if src_bytes and not is_pdf(src_bytes, src_name):
            sized_bytes = convert_image_bytes(src_bytes, "jpg", kb)
            bio = io.BytesIO(sized_bytes)
            bio.name = f"sized_{kb}kb.jpg"
            await target_msg.reply_document(
                document=bio,
                caption=f"Format: JPG | Actual Size: ~{len(sized_bytes) // 1024} KB (Target: {kb} KB)",
                reply_markup=main_menu_keyboard(),
            )
        else:
            await target_msg.reply_text(
                "Pehle 'Insert' se file bhejo aur 'Convert' se format chuno.",
                reply_markup=main_menu_keyboard(),
            )
    except Exception as e:
        logger.error("apply_size_and_send error: %s\n%s", e, traceback.format_exc())
        await target_msg.reply_text(f"Size process karte waqt error aaya: {e}", reply_markup=main_menu_keyboard())


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return

    try:
        await query.answer()
    except BadRequest:
        pass

    data = query.data or ""

    try:
        if data == "action_insert":
            context.user_data["waiting_file"] = True
            context.user_data["waiting_custom_size"] = False
            await safe_edit_text(query, "Ab apni file ya photo bhejo:")
            return

        if data == "action_convert":
            src_bytes = context.user_data.get("source_bytes")
            src_name = context.user_data.get("source_name", "")
            if not src_bytes:
                await safe_edit_text(
                    query,
                    "Koi file nahi mili. Pehle 'Insert' dabakar file bhejo.",
                    reply_markup=main_menu_keyboard(),
                )
                return

            if is_pdf(src_bytes, src_name):
                await safe_edit_text(
                    query,
                    "PDF ko kis format mein convert karna hai?",
                    reply_markup=pdf_convert_keyboard(),
                )
            else:
                await safe_edit_text(
                    query,
                    "Image ko kis format mein convert karna hai?",
                    reply_markup=image_convert_keyboard(),
                )
            return

        if data == "action_size":
            await safe_edit_text(
                query,
                "Converted file ka target size (KB) chuno:",
                reply_markup=size_keyboard(),
            )
            return

        if data == "action_back":
            context.user_data["waiting_custom_size"] = False
            await safe_edit_text(query, "Main menu:", reply_markup=main_menu_keyboard())
            return

        if data.startswith("fmt_"):
            fmt = data.split("_", 1)[1]
            src_bytes = context.user_data.get("source_bytes")
            src_name = context.user_data.get("source_name", "file")
            if not src_bytes:
                await safe_edit_text(query, "Pehle file insert karo.", reply_markup=main_menu_keyboard())
                return

            if is_pdf(src_bytes, src_name):
                pages = convert_pdf_to_images(src_bytes, fmt)
                context.user_data["converted_fmt"] = fmt
                context.user_data["converted_bytes"] = pages[0] if pages else None
                for idx, page_bytes in enumerate(pages, start=1):
                    bio = io.BytesIO(page_bytes)
                    bio.name = f"page_{idx}.{fmt}"
                    await query.message.reply_document(document=bio)
                await query.message.reply_text(
                    "Ab 'Size' dabakar size set kar sakte hain:",
                    reply_markup=main_menu_keyboard(),
                )
            else:
                kb = context.user_data.get("target_kb")
                out_bytes = convert_image_bytes(src_bytes, fmt, kb)
                context.user_data["converted_fmt"] = fmt
                context.user_data["converted_bytes"] = out_bytes
                ext = "pdf" if fmt == "pdf" else fmt
                bio = io.BytesIO(out_bytes)
                bio.name = f"converted.{ext}"
                await query.message.reply_document(
                    document=bio,
                    caption=f"Converted to {ext.upper()} (~{len(out_bytes) // 1024} KB). Size badalna ho toh 'Size' dabao.",
                    reply_markup=main_menu_keyboard(),
                )
            return

        if data == "sz_custom":
            context.user_data["waiting_custom_size"] = True
            await safe_edit_text(query, "Target size KB mein type karo (jaise 120 ya 450):")
            return

        if data.startswith("sz_"):
            kb = int(data.split("_", 1)[1])
            context.user_data["target_kb"] = kb
            await apply_size_and_send(query.message, context, kb)

    except Exception as e:
        logger.error("button_handler error (%s): %s\n%s", data, e, traceback.format_exc())
        await query.message.reply_text(
            f"Convert/Button action mein error aaya: {e}",
            reply_markup=main_menu_keyboard(),
        )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Unhandled Telegram error: %s\n%s", context.error, traceback.format_exc())


def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, handle_file))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
