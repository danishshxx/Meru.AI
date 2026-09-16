from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def get_mode_keyboard() -> InlineKeyboardMarkup:
    """
    Membuat Inline Keyboard berisi 3 tombol pilihan mode AI.
    Tombol disusun vertikal (satu per baris).

    callback_data yang dikirim:
    - 'mode_general'  -> Chat Biasa
    - 'mode_coding'   -> Mode Coding
    - 'mode_research' -> Mode Riset

    Akan ditangkap oleh handler di handlers/callbacks.py.
    """
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💬 Chat Biasa",
                    callback_data="mode_general",
                )
            ],
            [
                InlineKeyboardButton(
                    text="💻 Mode Coding",
                    callback_data="mode_coding",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔬 Mode Riset",
                    callback_data="mode_research",
                )
            ],
        ]
    )
    return keyboard