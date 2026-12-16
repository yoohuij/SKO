# SKO

Discord 서버의 DM 공지, 입퇴장 기록, 테러 감지와 복구를 담당하는 독립 봇입니다.

## Bot-Hosting.net 설정

| 항목 | 값 |
| --- | --- |
| 저장소 | https://github.com/yoohuij/SKO |
| 브랜치 | main |
| 런타임 | Python 3.12 이상 |
| 시작 파일 | bot.py |
| 설치 파일 | requirements.txt |
| 환경 변수 | SKO_TOKEN |
| 유지할 데이터 | sko.sqlite3 |

새 배포에서 Python을 선택하고 SKO 전용 토큰을 호스팅 환경 변수에 등록합니다. 시작 명령을 직접 입력하는 환경에서는 `python bot.py`를 사용합니다. 재배포 전에 DB를 별도로 백업하세요. 토큰, .env, SQLite 파일은 공개 저장소에 업로드하지 마세요.

## Discord 설정

1. Developer Portal의 Bot 탭에서 Server Members Intent를 켭니다.
2. bot 및 applications.commands 범위로 초대합니다. 채널 보기, 메시지 보내기, 링크 첨부, 파일 첨부, 메시지 기록 보기, 서버 관리(초대 조회), 감사 로그 보기, 채널 관리, 역할 관리, 멤버 차단 권한을 부여합니다. 봇 역할을 관리 대상 역할보다 위에 둡니다.
3. `/입퇴장로그생성`으로 입장·퇴장 채널을 연결합니다. 초대자를 특정할 수 없는 경우 초대 정보가 표시되지 않을 수 있습니다.
4. `/저장`을 실행하면 서버 구조와 멤버 역할을 저장하고 감지를 활성화합니다. 백업은 서버당 최근 1개입니다.

## 명령어와 권한

- `/공지`는 봇 소유자, 서버 소유자, 등록 관리자가 사용합니다. 입력창을 제출하면 해당 서버의 봇과 예외 유저를 제외한 멤버에게 **[SKO 공지]** DM을 보냅니다. 성공·실패·예외 집계는 실행자에게만 보입니다.
- `/관리자 부여·해제·목록`, `/예외설정`, `/예외목록`은 봇 소유자 전용입니다. 관리자와 DM 예외 유저는 모든 서버에 공통 적용됩니다.
- `/입퇴장로그생성`, `/저장`, `/해결`은 봇 또는 서버 소유자가 사용할 수 있습니다.
- 같은 실행자가 10초 안에 채널·역할을 합쳐 3개 이상 삭제하거나 5명 이상에게서 역할을 제거하면 기록합니다. 소유자는 자동 제재에서 제외합니다. 등록 관리자는 권한 정지 및 관리 역할 회수, 그 외 사용자는 자동 차단 대상입니다. 정상적인 일괄 작업도 감지될 수 있습니다. `/해결`은 의심자의 정지 해제 및 역할 복귀에 사용합니다.
- `/세팅`은 봇 소유자 전용입니다. 원본 서버와 삭제 예정 목록을 반드시 검토한 뒤 실행하세요. 기존 로그 채널이 재생성될 수 있으며 삭제된 대화와 스레드는 복구되지 않습니다. 지원되지 않는 채널은 백업에서 제외됩니다.

## PowerShell 실행

저장소 폴더에서 실행합니다.

```powershell
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
notepad .env
python bot.py
```

.env의 SKO_TOKEN= 뒤에 새 토큰을 넣고 저장합니다. 이후에는 가상환경을 활성화하고 `python bot.py`로 실행합니다. `python -m unittest -v`는 Discord에 연결하지 않고 임시 DB로 테스트합니다.
