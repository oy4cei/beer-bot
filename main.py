import os
import logging
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, filters
import database
import handlers
import ai_service

# Configure logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)

def main():
    # Initialize database
    database.init_db()
    
    # Configure AI
    ai_service.configure_ai()
    
    # Get token from environment variable or ask user to set it
    token = os.environ.get("BOT_TOKEN")
    if not token:
        print("Error: BOT_TOKEN environment variable not set.")
        return

    application = (ApplicationBuilder().token(token).connect_timeout(10).read_timeout(15)
                   .post_shutdown(ai_service.close_ai).build())

    application.add_handler(CommandHandler("start", handlers.start))
    application.add_handler(CommandHandler("menu", handlers.menu))
    application.add_handler(CommandHandler("top", handlers.top))
    application.add_handler(CommandHandler("stats", handlers.stats))
    application.add_handler(CommandHandler("chat", handlers.handle_text))
    application.add_handler(CallbackQueryHandler(handlers.handle_menu_callback))
    application.add_handler(MessageHandler(filters.PHOTO, handlers.handle_photo))
    application.add_handler(MessageHandler(filters.VOICE, handlers.handle_voice))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.handle_text))


    print("Bot is running...")
    application.run_polling()

if __name__ == '__main__':
    main()
