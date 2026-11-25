# Recording the demo GIF

1. `python tasks.py quickstart` (or `python tasks.py ui --skip-build`) with `LLM_PROVIDER=gemini` and a key in `.env`.
2. Open http://127.0.0.1:8000 in a window about 1100 px wide.
3. Record with ScreenToGif (Windows) or any screen recorder:
   - click "Can Gamma dispatch on 3 Nov?" and let the progress lines run (cut the waiting with a speed-up);
   - show the verdict and key figures, click a reference chip to open the evidence drawer, open the Plan/Trace/Signals panel;
   - click a follow-up chip ("What if PO 4005 arrives on 2 Nov?").
4. Keep it under 60 seconds and under 10 MB. Save as `docs/media/demo.gif`, then uncomment the image line in `README.md`.
