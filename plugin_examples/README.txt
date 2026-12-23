JARVIS 4.0 PLUGINS

1. Copy a trusted .py plugin into %APPDATA%\JARVIS\plugins
2. Each plugin must expose register(api).
3. Call api["register_command"]("your command prefix", callback).
4. Restart JARVIS. Say "plugins" to see the plugin folder.

IMPORTANT: Plugins are Python code and run with your Windows user permissions.
Only install code you wrote or trust. A malicious plugin can access your files.
