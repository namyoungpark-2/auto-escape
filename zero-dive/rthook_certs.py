# PyInstaller 런타임 훅: 번들 안 OpenSSL의 기본 CA 경로는 빌드 머신(Homebrew) 경로라 다른 Mac에는 없다.
# urllib(zeroworld_fire.py)의 HTTPS 검증이 실패하지 않도록 동봉된 certifi 묶음을 쓴다(requests와 같은 묶음).
import os
import certifi
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
