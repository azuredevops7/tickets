sudo apt install python3-full python3-venv   # if not already installed
python3 -m venv .venv
source .venv/bin/activate

pip install fastapi uvicorn requests


uvicorn app:app --host 0.0.0.0 --port 8000


{"email": "a@x.io", "password": "secret1"}


=======================================


{
  "token": "1b3jQYJVR3eGlTwn2hNmO1TS0V4M7Xq3zdHbsvZaItc"
}



{
  "user_id": "3fb0dd1e-4201-4aa6-a268-2a1e152d927e",
  "token": "fnFUrOWVRTcaMI9xmqlDfaqMBy7pE3e07E7X0x-4p74"
}


=============================================


