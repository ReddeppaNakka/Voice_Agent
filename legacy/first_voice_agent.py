import whisper
import sounddevice as sd
import scipy.io.wavfile as wav
import subprocess
from gtts import gTTS
import os

model = whisper.load_model("base")

def record_audio(filename="input.wav", duration=5, fs=16000):
    print("Speak now...")
    recording = sd.rec(int(duration * fs), samplerate=fs, channels=1)
    sd.wait()
    wav.write(filename, fs, recording)
    print("Recording complete.")

def speech_to_text(filename="input.wav"):
    result = model.transcribe(filename, language="en")
    return result["text"]


def get_llm_response(text):
    result = subprocess.run(
        ["ollama", "run", "mistral"],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8"   
    )
    return result.stdout.strip()


def text_to_speech(text):
    tts = gTTS(text=text, lang="en")
    tts.save("response.mp3")
    os.system("start response.mp3")

record_audio()
user_text = speech_to_text()
print("You said:", user_text)

response = get_llm_response(user_text)
print("AI:", response)

text_to_speech(response)
