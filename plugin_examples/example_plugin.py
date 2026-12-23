"""Copy this file to %APPDATA%\\JARVIS\\plugins to enable the sample command."""
def register(api):
    def hello(command):
        return "Hello. This response came from your first JARVIS plugin."
    api["register_command"]("plugin hello", hello)
