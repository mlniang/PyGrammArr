#!/usr/bin/env python3

import logging
import os

from dotenv import load_dotenv
from pyarr import Sonarr, Radarr
from rich.logging import RichHandler
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, 
    MessageHandler, filters, ContextTypes, ConversationHandler
)
from telegram.warnings import PTBUserWarning
from warnings import filterwarnings

# --- Load Environment Variables ---
load_dotenv()

HOST = os.getenv('HOST', '127.0.0.1')
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
SONARR_PORT = int(os.getenv('SONARR_PORT', '8989'))
SONARR_PATH = os.getenv('SONARR_PATH', '')
SONARR_API_KEY = os.getenv('SONARR_API_KEY')
RADARR_PORT = int(os.getenv('RADARR_PORT', '7878'))
RADARR_PATH = os.getenv('RADARR_PATH', '')
RADARR_API_KEY = os.getenv('RADARR_API_KEY')
USE_TLS = bool(os.getenv('USE_TLS', '1'))

# --- Rich Logging Setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="[%X]",
    handlers=[RichHandler(rich_tracebacks=True, markup=True)]
)
log = logging.getLogger("arr_bot")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

# --- Conversation States ---
ASK_TERM, SELECT_ITEM, SELECT_PATH, SELECT_PROFILE, SELECT_SEASONS = range(5)

# --- Initialize PyArr Clients ---
if not all([HOST, SONARR_PORT, SONARR_API_KEY, RADARR_PORT, RADARR_API_KEY]):
    log.error("[bold red]Missing API credentials in .env file![/bold red]")

sonarr = Sonarr(host=HOST, api_key=SONARR_API_KEY, port=SONARR_PORT, tls=USE_TLS, base_path=SONARR_PATH, api_ver='v3')
radarr = Radarr(host=HOST, api_key=RADARR_API_KEY, port=RADARR_PORT, tls=USE_TLS, base_path=RADARR_PATH, api_ver='v3')

def get_api(service: str):
    return sonarr if service == 'sonarr' else radarr

def lookup(service: str, term: str):
    if service == 'sonarr':
        return sonarr.series.lookup(term)
    else:
        return radarr.movie.lookup(term)

# --- Command Handlers ---
async def start_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    command = update.message.text.split()[0].lower()
    service = 'sonarr' if 'sonarr' in command else 'radarr'
    context.user_data['service'] = service
    
    log.info(f"User [cyan]{update.effective_user.first_name}[/cyan] initiated [green]{service}[/green] search.")
    item_type = 'show' if service == 'sonarr' else 'movie'
    await update.message.reply_text(f"What {item_type} are you looking for ?")
    return ASK_TERM

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    help_text = (
        "*Media Search Bot*\n"
        "/sonarr - Search and add a TV Show\n"
        "/radarr - Search and add a Movie\n"
        "/cancel - Abort the current operation"
    )
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    log.info("Operation cancelled by user.")
    
    if update.callback_query:
        await update.callback_query.answer()
        # Remove the photo and replace with text confirming cancellation
        await update.callback_query.edit_message_media(
            media=InputMediaPhoto("https://placehold.co/600x400/2a2a2a/ffffff.png?text=Cancelled", caption="Operation cancelled.")
        )
    else:
        await update.message.reply_text("Operation cancelled.")
        
    context.user_data.clear()
    return ConversationHandler.END

# --- Step 1: Perform Search and Show First Item ---
async def handle_search_term(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    term = update.message.text
    service = context.user_data['service']
    
    msg = await update.message.reply_text(f"Searching {service.title()} for '{term}'... Please wait.")
    log.info(f"Searching {service} for: [yellow]{term}[/yellow]")
    
    try:
        results = lookup(service, term)
    except Exception as e:
        log.error(f"Search failed: {str(e)}")
        await msg.edit_text("Failed to connect to the server.")
        return ConversationHandler.END
    
    if not results:
        await msg.edit_text("No results found. Try a different search term.")
        return ConversationHandler.END
        
    context.user_data['results'] = results
    context.user_data['current_index'] = 0
    
    # Delete the "Searching..." message to cleanly replace it with the photo
    await msg.delete()
    return await show_item(update, context)

async def show_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    results = context.user_data['results']
    idx = context.user_data['current_index']
    item = results[idx]
    
    title = item.get('title', 'Unknown')
    year = item.get('year', 'N/A')
    
    # Safely get and truncate the overview to fit nicely
    overview = item.get('overview', 'No description available.')
    if len(overview) > 400:
        overview = overview[:397] + "..."
        
    caption = f"*{title} ({year})*\nResult {idx + 1} of {len(results)}\n\n{overview}"
    
    # Extract the poster URL
    poster_url = "https://placehold.co/600x900/2a2a2a/ffffff.png?text=No+Poster"
    for img in item.get('images', []):
        if img.get('coverType') == 'poster':
            poster_url = img.get('remoteUrl')
            context.user_data['poster_url'] = poster_url
            break

    # Build the buttons
    keyboard = []
    keyboard.append([InlineKeyboardButton("✅ Select", callback_data="select_current")])
    
    if idx < len(results) - 1:
        keyboard.append([InlineKeyboardButton("➡️ Next Result", callback_data="next_item")])
        
    keyboard.append([InlineKeyboardButton("❌ Abort", callback_data="abort_search")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    try:
        if update.callback_query:
            await update.callback_query.edit_message_media(
                media=InputMediaPhoto(media=poster_url, caption=caption, parse_mode='Markdown'),
                reply_markup=reply_markup
            )
        else:
            await update.message.reply_photo(
                photo=poster_url,
                caption=caption,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    except Exception as e:
        log.error(f"Failed to send image: {e}. Falling back to default placeholder.")
        # Fallback if the remoteUrl from Sonarr/Radarr is broken or blocked by Telegram
        fallback_url = "https://placehold.co/600x900/2a2a2a/ffffff.png?text=Image+Load+Error"
        if update.callback_query:
            await update.callback_query.edit_message_media(
                media=InputMediaPhoto(media=fallback_url, caption=caption, parse_mode='Markdown'),
                reply_markup=reply_markup
            )
        else:
            await update.message.reply_photo(
                photo=fallback_url,
                caption=caption,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
            
    return SELECT_ITEM

# --- Step 2: Handle Button Selection & Ask Path ---
async def handle_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "abort_search":
        return await cancel(update, context)
        
    if data == "next_item":
        context.user_data['current_index'] += 1
        return await show_item(update, context)
        
    if data == "select_current":
        idx = context.user_data['current_index']
        selected_item = context.user_data['results'][idx]
        context.user_data['selected_item'] = selected_item
        
        log.info(f"Selected item: [magenta]{selected_item.get('title')}[/magenta]")
        
        # Replace the photo with a text prompt for the next steps
        
        await query.edit_message_media(
            media=InputMediaPhoto(
                context.user_data.get('poster_url', 'https://placehold.co/600x200/2a2a2a/ffffff.png?text=Configuring+Item...'), 
                caption=f"Selected: *{selected_item.get('title')}*\nFetching paths...", 
                parse_mode='Markdown'
            )
        )
        
        api = get_api(context.user_data['service'])
        try:
            paths = api.root_folder.get()
        except Exception as e:
            log.error(f"Failed to fetch paths: {e}")
            await query.edit_message_caption(caption="Error communicating with server.")
            return ConversationHandler.END
        
        if len(paths) == 1:
            context.user_data['path'] = paths[0]['path']
            return await ask_profile(update, context)
        else:
            keyboard = [[InlineKeyboardButton(p['path'], callback_data=f"path_{i}")] for i, p in enumerate(paths)]
            context.user_data['available_paths'] = paths
            
            await query.edit_message_caption(
                caption="Where should this be saved?", 
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return SELECT_PATH

# --- Step 3: Handle Path Selection & Ask Profile ---
async def handle_path(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    idx = int(query.data.split("_")[1])
    context.user_data['path'] = context.user_data['available_paths'][idx]['path']
    
    return await ask_profile(update, context)

async def ask_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    api = get_api(context.user_data['service'])
    profiles = api.quality_profile.get()
    context.user_data['available_profiles'] = profiles
    
    keyboard = [[InlineKeyboardButton(p['name'], callback_data=f"profile_{p['id']}")] for p in profiles]
    
    caption_text = "Select a Quality Profile:"
    if update.callback_query:
        await update.callback_query.edit_message_caption(
            caption=caption_text, 
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    else:
        # Fallback theoretically not reached in this flow, but safe to have
        await update.effective_message.reply_text(caption_text, reply_markup=InlineKeyboardMarkup(keyboard))
        
    return SELECT_PROFILE

# --- Step 4: Handle Profile Selection & Ask Seasons (or Add Movie) ---
async def handle_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    profile_id = int(query.data.split("_")[1])
    context.user_data['profile_id'] = profile_id
    service = context.user_data['service']
    
    if service == 'radarr':
        return await add_media(update, context)
    else:
        item = context.user_data['selected_item']
        seasons = item.get('seasons', [])
        
        if len(seasons) <= 1:
            context.user_data['selected_seasons'] = [s['seasonNumber'] for s in seasons]
            return await add_media(update, context)
            
        context.user_data['all_seasons'] = [s['seasonNumber'] for s in seasons]
        context.user_data['selected_seasons'] = [] 
        
        return await show_seasons_keyboard(query, context)

# --- Step 5: Handle Season Selection (Sonarr Only) ---
async def show_seasons_keyboard(query, context):
    all_s = context.user_data['all_seasons']
    sel_s = context.user_data['selected_seasons']
    
    keyboard = []
    row = []
    for s in all_s:
        label = f"✅ Season {s}" if s in sel_s else f"Season {s}"
        row.append(InlineKeyboardButton(label, callback_data=f"season_{s}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    # Add the "All Seasons" button and "Next" button
    keyboard.append([InlineKeyboardButton("✅ All Seasons", callback_data="season_all")])

    keyboard.append([InlineKeyboardButton("Next (Add Show) ➡️", callback_data="season_next")])
    
    await query.edit_message_caption(
        caption="Select seasons to monitor, then click Next:", 
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return SELECT_SEASONS

async def handle_seasons(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    data = query.data
    
    if data == "season_all":
        # Select all seasons and immediately proceed to adding the media
        context.user_data['selected_seasons'] = list(context.user_data['all_seasons'])
        return await add_media(update, context)
        
    elif data == "season_next":
        # Proceed with currently selected seasons
        return await add_media(update, context)
        
    elif data.startswith("season_"):
        # Toggle individual season selection
        season_num = int(data.split("_")[1])
        sel_s = context.user_data['selected_seasons']
        
        if season_num in sel_s:
            sel_s.remove(season_num)
        else:
            sel_s.append(season_num)
            
        return await show_seasons_keyboard(query, context)

# --- Step 6: Final Submission to API ---
async def add_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    service = context.user_data['service']
    api = get_api(service)
    item = context.user_data['selected_item']
    path = context.user_data['path']
    profile_id = context.user_data['profile_id']
    
    query = update.callback_query
    await query.edit_message_caption(caption="Submitting to server... Please wait.")
    
    try:
        if service == 'radarr':
            api.movie.add(
                movie=item, 
                root_dir=path, 
                quality_profile_id=profile_id, 
                monitored=True, 
                search_for_movie=True,
                minimum_availability='released'
            )
        else:
            selected_seasons = context.user_data.get('selected_seasons', [])
            for s in item.get('seasons', []):
                s['monitored'] = s['seasonNumber'] in selected_seasons
            
            # lang_profiles = api.get_language_profile()
            lang_id = 1 #lang_profiles[0]['id'] if lang_profiles else 1
            
            api.series.add(
                series=item, 
                quality_profile_id=profile_id, 
                language_profile_id=lang_id, 
                root_dir=path, 
                season_folder=True, 
                monitored=True, 
                search_for_missing_episodes=True
            )
        
        title = item.get('title', 'Item')
        log.info(f"[green]Successfully added '{title}' to {service}.[/green]")
        
        await query.edit_message_media(
            media=InputMediaPhoto(context.user_data.get('poster_url', 'https://placehold.co/600x400/2a2a2a/ffffff.png?text=Success'), 
            caption=f"✅ Successfully added *{title}* and started the search!", 
            parse_mode='Markdown')
        )
        
    except Exception as e:
        log.error(f"[red]Error adding media: {str(e)}[/red]")
        await query.edit_message_caption(caption=f"❌ Failed to add. Error: {str(e)}")
        
    context.user_data.clear()
    return ConversationHandler.END

# --- Main Setup ---
def main():
    if not TELEGRAM_TOKEN:
        log.fatal("[bold red]TELEGRAM_TOKEN is missing in the .env file![/bold red]")
        return

    app = Application.builder().token(TELEGRAM_TOKEN).build()

    filterwarnings(action="ignore", message=r".*CallbackQueryHandler", category=PTBUserWarning)
    
    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('sonarr', start_search),
            CommandHandler('radarr', start_search)
        ],
        states={
            ASK_TERM: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_search_term)],
            SELECT_ITEM: [CallbackQueryHandler(handle_selection, pattern="^(select_current|next_item|abort_search)$")],
            SELECT_PATH: [CallbackQueryHandler(handle_path, pattern="^path_")],
            SELECT_PROFILE: [CallbackQueryHandler(handle_profile, pattern="^profile_")],
            SELECT_SEASONS: [CallbackQueryHandler(handle_seasons, pattern="^season_")]
        },
        fallbacks=[CommandHandler('cancel', cancel)]
    )
    
    app.add_handler(CommandHandler('help', help_command))
    app.add_handler(conv_handler)
    
    log.info("[bold green]Bot is running...[/bold green]")
    app.run_polling()

if __name__ == '__main__':
    main()