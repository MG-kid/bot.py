import io
import logging
import os
import re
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


def sanitize_pdf_name(raw_name: str, default: str = "converted_file") -> str:
    name = raw_name.strip()
    if name.lower().endswith(".pdf"):
        name = name[:-4]
    name = re.sub(r'[\\/*?:"<>|]+', "_", name).strip()
    name = re.sub(r"\s+", "_", name)
    return f"{name or default}.pdf"


def main_menu_keyboard(batch_count: int = 0, has_pdf: bool = False) -> InlineKeyboardMarkup:
    insert_label = f"Insert ({batch_count})" if batch_count > 0 else "Insert"
    rows = [
        [
            InlineKeyboardButton(insert_label, callback_data="action_insert"),
            InlineKeyboardButton("Convert", callback_data="action_convert"),
            InlineKeyboardButton("Size", callback_data="action_size"),
        ]
    ]
    if has_pdf:
        rows.append([InlineKeyboardButton("PDF Name Rakho", callback_data="action_pdf_name")])
    return InlineKeyboardMarkup(rows)


def image_convert_keyboard(batch_count: int = 0) -> InlineKeyboardMarkup:
    rows = []
    if batch_count >= 2:
        rows.append(
            [InlineKeyboardButton(f"Merge {batch_count} Images to PDF", callback_data="fmt_merge_pdf")]
        )
    rows.append(
        [
            InlineKeyboardButton("JPG", callback_data="fmt_jpg"),
            InlineKeyboardButton("PNG", callback_data="fmt_png"),
            InlineKeyboardButton("PDF", callback_data="fmt_pdf"),
        ]
    )
    rows.append([InlineKeyboardButton("Back", callback_data="action_back")])
    return InlineKeyboardMarkup(rows)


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


def merge_images_to_pdf(image_bytes_list: list[bytes]) -> bytes:
    doc = fitz.open()
    try:
        for raw in image_bytes_list:
            img = open_clean_image(raw)
            if img.mode not in ("RGB", "L"):
                if "A" in img.getbands():
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    bg.paste(img.convert("RGB"), mask=img.getchannel("A"))
                    img = bg
                else:
                    img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")

            img_buf = io.BytesIO()
            img.save(img_buf, format="JPEG", quality=88, optimize=True)
            img_bytes = img_buf.getvalue()

            with fitz.open(stream=img_bytes, filetype="jpeg") as img_doc:
                rect = img_doc[0].rect
                page = doc.new_page(width=rect.width, height=rect.height)
                page.insert_image(rect, stream=img_bytes)

        out = io.BytesIO()
        doc.save(out, deflate=True)
        return out.getvalue()
    finally:
        doc.close()


def convert_image_bytes(raw_bytes: bytes, target_fmt: str, target_kb: int | None = None) -> bytes:
    img = open_clean_image(raw_bytes)
    fmt = target_fmt.upper()
    if fmt == "JPG":
        fmt = "JPEG"

    if fmt == "PDF":
        return merge_images_to_pdf([raw_bytes])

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


async def send_pdf_with_name(target_msg, context: ContextTypes.DEFAULT_TYPE, pdf_bytes: bytes, caption: str = ""):
    batch_count = len(context.user_data.get("batch_images", []))
    pdf_filename = context.user_data.get("custom_pdf_name") or "converted_file.pdf"
    bio = io.BytesIO(pdf_bytes)
    bio.name = pdf_filename
    await target_msg.reply_document(
        document=bio,
        caption=caption or f"PDF Name: {pdf_filename}",
        reply_markup=main_menu_keyboard(batch_count, has_pdf=True),
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "Step 1: 'Insert' dabao aur 1 ya multiple photos/files bhejo.\n"
        "Step 2: 'Convert' dabakar format ya Merge PDF chuno.\n"
        "Step 3: 'Size' dabakar size set karo ya 'PDF Name Rakho' se naam do.",
        reply_markup=main_menu_keyboard(0, has_pdf=False),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    batch_count = len(context.user_data.get("batch_images", []))
    has_pdf = bool(context.user_data.get("last_pdf_bytes"))

    if context.user_data.get("waiting_pdf_name"):
        if not text:
            await update.message.reply_text("Koi valid PDF naam type karo.")
            return
        pdf_filename = sanitize_pdf_name(text)
        context.user_data["waiting_pdf_name"] = False
        context.user_data["custom_pdf_name"] = pdf_filename

        pdf_bytes = context.user_data.get("last_pdf_bytes")
        if pdf_bytes:
            await send_pdf_with_name(
                update.message,
                context,
                pdf_bytes,
                caption=f"PDF ready! File Name: {pdf_filename}",
            )
        else:
            await update.message.reply_text(
                f"PDF naam '{pdf_filename}' set ho gaya! Ab PDF convert/merge karo.",
                reply_markup=main_menu_keyboard(batch_count, has_pdf=has_pdf),
            )
        return

    if context.user_data.get("waiting_custom_size"):
        if text.isdigit() and int(text) > 0:
            kb = int(text)
            context.user_data["waiting_custom_size"] = False
            context.user_data["target_kb"] = kb
            await apply_size_and_send(update.message, context, kb)
        else:
            await update.message.reply_text("Sirf valid number likho (jaise 150 ya 350).")


async def handle_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    batch_list = context.user_data.setdefault("batch_images", [])
    has_pdf = bool(context.user_data.get("last_pdf_bytes"))

    if not context.user_data.get("waiting_file"):
        await msg.reply_text(
            "Pehle 'Insert' button dabao, uske baad file/photos bhejo.",
            reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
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
            await msg.reply_text(
                "File khali hai, dobara bhejo.",
                reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
            )
            return

        context.user_data["source_bytes"] = raw_bytes
        context.user_data["source_name"] = fname
        context.user_data["converted_bytes"] = None
        context.user_data["converted_fmt"] = None

        if not is_pdf(raw_bytes, fname):
            batch_list.append(raw_bytes)

        count = len(batch_list)
        if not is_pdf(raw_bytes, fname) and count >= 1:
            info = (
                f"Image add ho gayi ({fname})! Total: {count} image(s).\n"
                "Aur images bhej sakte hain ya 'Convert' dabakar PDF/format chunein:"
            )
        else:
            info = f"File insert ho gayi ({fname}). Ab 'Convert' dabao aur format chuno:"

        await msg.reply_text(info, reply_markup=main_menu_keyboard(count, has_pdf=has_pdf))
    except Exception as e:
        logger.error("handle_file error: %s\n%s", e, traceback.format_exc())
        await msg.reply_text(
            f"File load karte waqt error aaya: {e}",
            reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
        )


async def apply_size_and_send(target_msg, context: ContextTypes.DEFAULT_TYPE, kb: int):
    batch_count = len(context.user_data.get("batch_images", []))
    has_pdf = bool(context.user_data.get("last_pdf_bytes"))
    try:
        conv_bytes = context.user_data.get("converted_bytes")
        conv_fmt = context.user_data.get("converted_fmt")
        src_bytes = context.user_data.get("source_bytes")
        src_name = context.user_data.get("source_name", "file")

        if conv_bytes and conv_fmt:
            if conv_fmt == "pdf":
                await target_msg.reply_text(
                    "PDF ke liye direct KB compression abhi supported nahi hai; JPG ya PNG chuno.",
                    reply_markup=main_menu_keyboard(batch_count, has_pdf=has_pdf),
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
                reply_markup=main_menu_keyboard(batch_count, has_pdf=has_pdf),
            )
            return

        if src_bytes and not is_pdf(src_bytes, src_name):
            sized_bytes = convert_image_bytes(src_bytes, "jpg", kb)
            bio = io.BytesIO(sized_bytes)
            bio.name = f"sized_{kb}kb.jpg"
            await target_msg.reply_document(
                document=bio,
                caption=f"Format: JPG | Actual Size: ~{len(sized_bytes) // 1024} KB (Target: {kb} KB)",
                reply_markup=main_menu_keyboard(batch_count, has_pdf=has_pdf),
            )
        else:
            await target_msg.reply_text(
                "Pehle 'Insert' se file bhejo aur 'Convert' se format chuno.",
                reply_markup=main_menu_keyboard(batch_count, has_pdf=has_pdf),
            )
    except Exception as e:
        logger.error("apply_size_and_send error: %s\n%s", e, traceback.format_exc())
        await target_msg.reply_text(
            f"Size process karte waqt error aaya: {e}",
            reply_markup=main_menu_keyboard(batch_count, has_pdf=has_pdf),
        )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return

    try:
        await query.answer()
    except BadRequest:
        pass

    data = query.data or ""
    batch_list = context.user_data.setdefault("batch_images", [])
    has_pdf = bool(context.user_data.get("last_pdf_bytes"))

    try:
        if data == "action_insert":
            context.user_data["waiting_file"] = True
            context.user_data["waiting_custom_size"] = False
            context.user_data["waiting_pdf_name"] = False
            await safe_edit_text(
                query,
                "Insert mode ON! Ab 1 ya multiple photos/files bhejo. Jab ho jaye toh 'Convert' dabao:",
            )
            return

        if data == "action_pdf_name":
            context.user_data["waiting_pdf_name"] = True
            context.user_data["waiting_custom_size"] = False
            await safe_edit_text(
                query,
                "Apni PDF ka naam type karo (jaise my_notes ya doc_1 — .pdf apne aap lag jayega):",
            )
            return

        if data == "action_convert":
            context.user_data["waiting_file"] = False
            src_bytes = context.user_data.get("source_bytes")
            src_name = context.user_data.get("source_name", "")

            if not src_bytes and not batch_list:
                await safe_edit_text(
                    query,
                    "Koi file nahi mili. Pehle 'Insert' dabakar file bhejo.",
                    reply_markup=main_menu_keyboard(0, has_pdf=has_pdf),
                )
                return

            if src_bytes and is_pdf(src_bytes, src_name) and not batch_list:
                await safe_edit_text(
                    query,
                    "PDF ko kis format mein convert karna hai?",
                    reply_markup=pdf_convert_keyboard(),
                )
            else:
                await safe_edit_text(
                    query,
                    f"Option chuno ({len(batch_list)} image(s) ready):",
                    reply_markup=image_convert_keyboard(len(batch_list)),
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
            context.user_data["waiting_pdf_name"] = False
            await safe_edit_text(
                query,
                "Main menu:",
                reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
            )
            return

        if data == "fmt_merge_pdf":
            if len(batch_list) < 2:
                await safe_edit_text(
                    query,
                    "Merge ke liye kam se kam 2 images bhejo.",
                    reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
                )
                return

            total_imgs = len(batch_list)
            merged_pdf = merge_images_to_pdf(batch_list)
            context.user_data["batch_images"] = []
            context.user_data["converted_fmt"] = "pdf"
            context.user_data["converted_bytes"] = merged_pdf
            context.user_data["last_pdf_bytes"] = merged_pdf

            pdf_filename = context.user_data.get("custom_pdf_name") or "merged_images.pdf"
            await send_pdf_with_name(
                query.message,
                context,
                merged_pdf,
                caption=(
                    f"{total_imgs} images ek PDF mein merge ho gayi hain "
                    f"(Name: {pdf_filename} | ~{len(merged_pdf) // 1024} KB). "
                    "Naam badalna ho toh 'PDF Name Rakho' dabao."
                ),
            )
            return

        if data.startswith("fmt_"):
            fmt = data.split("_", 1)[1]
            src_bytes = context.user_data.get("source_bytes")
            src_name = context.user_data.get("source_name", "file")
            if not src_bytes:
                await safe_edit_text(
                    query,
                    "Pehle file insert karo.",
                    reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
                )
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
                    reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
                )
            elif fmt == "pdf":
                kb = context.user_data.get("target_kb")
                out_bytes = convert_image_bytes(src_bytes, "pdf", kb)
                context.user_data["converted_fmt"] = "pdf"
                context.user_data["converted_bytes"] = out_bytes
                context.user_data["last_pdf_bytes"] = out_bytes
                pdf_filename = context.user_data.get("custom_pdf_name") or "converted.pdf"
                await send_pdf_with_name(
                    query.message,
                    context,
                    out_bytes,
                    caption=(
                        f"Converted to PDF (Name: {pdf_filename} | ~{len(out_bytes) // 1024} KB). "
                        "Naam badalna ho toh 'PDF Name Rakho' dabao."
                    ),
                )
            else:
                kb = context.user_data.get("target_kb")
                out_bytes = convert_image_bytes(src_bytes, fmt, kb)
                context.user_data["converted_fmt"] = fmt
                context.user_data["converted_bytes"] = out_bytes
                bio = io.BytesIO(out_bytes)
                bio.name = f"converted.{fmt}"
                await query.message.reply_document(
                    document=bio,
                    caption=f"Converted to {fmt.upper()} (~{len(out_bytes) // 1024} KB). Size badalna ho toh 'Size' dabao.",
                    reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
                )
            return

        if data == "sz_custom":
            context.user_data["waiting_custom_size"] = True
            context.user_data["waiting_pdf_name"] = False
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
            reply_markup=main_menu_keyboard(len(batch_list), has_pdf=has_pdf),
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
