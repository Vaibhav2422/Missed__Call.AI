# API Setup Guide - MissedCall.AI

## Quick Setup (For Submission)

### Option 1: With OpenAI API (Recommended - Better Explanations)
1. Get your OpenAI API key from: https://platform.openai.com/api-keys
2. Create a `.env` file in the `missedcall-ai` folder
3. Add this line:
   ```
   OPENAI_API_KEY=sk-your-actual-key-here
   ```

### Option 2: With Gemini API (Free Alternative)
1. Get your Gemini API key from: https://makersuite.google.com/app/apikey
2. Create a `.env` file in the `missedcall-ai` folder
3. Add this line:
   ```
   GEMINI_API_KEY=your-gemini-key-here
   ```

### Option 3: Without API Keys (Works with Intelligent Fallbacks)
- The app will work without API keys!
- It provides intelligent, detailed explanations based on context
- Supports all languages (English, Hindi, Marathi, Tamil, Telugu, Malayalam, Bengali)
- Explanations are context-aware and helpful

## Features

✅ **Multi-language Support**: Works in 7 languages
✅ **Intelligent Fallbacks**: Works even without API keys
✅ **Context-Aware**: Uses SMS history, caller type, and user input
✅ **Detailed Explanations**: Comprehensive analysis with action recommendations

## Testing

1. Start the app: `python run_app.py`
2. Open: http://localhost:8501
3. Try different phone numbers and languages
4. Check API status: http://localhost:8000/api-status

## Troubleshooting

- If explanations are generic: Check backend logs for errors
- If API not working: Verify `.env` file exists and has correct key
- Check logs: Look at terminal where backend is running
