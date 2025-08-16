import os, json
from pathlib import Path
import pyupbit
import schedule
import time
import pandas

from config.log_class import *
from config.slack import *

KEYFILE_DEFAULT = r"D:\upbit_keys.json"

def load_upbit_keys():
    """
    UPBIT_KEYFILE 환경변수 > 기본 경로 순으로 키 파일을 읽고 검증.
    """
    keyfile = os.environ.get("UPBIT_KEYFILE", KEYFILE_DEFAULT)
    p = Path(keyfile)

    if not p.exists():
        raise FileNotFoundError(f"Upbit key file not found: {p}")

    with p.open("r", encoding="utf-8") as f:
        data = json.load(f)

    access = (data.get("access_key") or "").strip()
    secret = (data.get("secret_key") or "").strip()

    if not access or not secret:
        raise ValueError("Invalid key file: 'access_key' or 'secret_key' missing/empty")

    return access, secret

class Volatility_main():
    def __init__(self):
        super().__init__()
        pandas.set_option("display.max_rows", None)
        pandas.set_option("display.max_columns", None)
        self.logging = Logging() # 로깅
        self.slack = MyMsg() # 슬랙

        self.logging.logger.debug("__init__")
        self.slack.send_msg("-----<PROGRAM START>-----")

        # 🔐 업비트 API 키 로딩 (하드코딩 제거)
        try:
            access_key, secret_key = load_upbit_keys()
        except Exception as e:
            # 키 관련 에러는 슬랙에 전체 내용을 보내지 말 것 (민감정보 노출 방지)
            self.logging.logger.error(f"Failed to load Upbit keys: {e}")
            raise

        # upbit 인스턴스
        self.upbit = pyupbit.Upbit(access_key, secret_key)

        # 변수 모음
        self.coin_info = pandas.DataFrame()

        self.coin_list = []

        # 초기 함수 시작
        self.initial_setup()

        self.update_coin_info()

        self.routine()

        # 실행 주기 설정
        schedule.every().day.at("09:00:00").do(self.bulk_sell) # 전량매도
        schedule.every().day.at("09:00:01").do(self.initial_setup) # dataframe coin_info 초기화
        schedule.every().day.at("09:00:02").do(self.update_coin_info) # dataframe coin_info 업데이트
        schedule.every().day.at("09:00:03").do(self.routine) # routine 시작

        while True:
            schedule.run_pending()
            time.sleep(1)

    # 최초 coin_info 만들기
    def initial_setup(self):
        self.logging.logger.debug("def initial_setup")
        self.coin_info = pandas.DataFrame()
        self.coin_info["coin_name"] = pyupbit.get_tickers(fiat="KRW")
        self.coin_info = pandas.concat([self.coin_info, pandas.DataFrame([{'coin_name': 'KRW-KRW'}])], ignore_index=True)
        self.coin_info.set_index(keys="coin_name", inplace=True)
        self.coin_info["balance"] = 0.0
        self.coin_info["standard_price"] = 0.0
        self.coin_info["open_today"] = 0.0
        self.coin_info["high_yesterday"] = 0.0
        self.coin_info["low_yesterday"] = 0.0
        self.coin_info["whether_to_buy"] = "X"

    def update_coin_info(self):
        self.get_standard_price()  # 당일 시가 조회

        balance_list = self.upbit.get_balances()
        if not balance_list:
            self.logging.logger.debug("no balances")
            return

        # 잔고 기준으로 보유/매수가능 표시 업데이트
        for b in balance_list:
            try:
                cur = b.get("currency")  # 예: 'BTC', 'ETH', 'KRW', ...
                if cur in {"SLS", "VTHO", "SOLO"}:
                    continue

                # 업비트는 KRW도 currency로 줌 → 우리 포맷에 맞게 변환
                coin_name = f"KRW-{cur}" if cur != "KRW" else "KRW-KRW"

                # 인덱스에 없을 수도 있으니 보장
                self.ensure_row(coin_name)

                # 문자열 balance → float
                bal = self.to_float(b.get("balance"))

                # 더 단순/안전한 단일 셀 대입: at / loc[coin, col]
                self.coin_info.at[coin_name, "balance"] = bal

                # 잔고가 있으면 오늘은 매수하지 않도록 플래그 'O'
                self.coin_info.at[coin_name, "whether_to_buy"] = "O" if bal > 0 else self.coin_info.at[
                    coin_name, "whether_to_buy"]
            except Exception as e:
                self.logging.logger.debug(f"update_coin_info row error: {e}")

        self.logging.logger.debug(self.coin_info)

    def get_standard_price(self):  # 당일 시가 조회
        self.logging.logger.debug("def get_standar_price")

        targets = ["KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-ADA", "KRW-MATIC", "KRW-DOGE"]
        k = 0.5  # 변동성 돌파 계수

        for coin_name in targets:
            # 인덱스 보장
            if coin_name not in self.coin_info.index:
                self.coin_info.loc[coin_name] = {
                    "balance": 0.0, "standard_price": 0.0, "open_today": 0.0,
                    "high_yesterday": 0.0, "low_yesterday": 0.0, "whether_to_buy": "X"
                }

            # 최대 3회 재시도
            ohlcv = None
            for _ in range(3):
                try:
                    ohlcv = pyupbit.get_ohlcv(coin_name, interval="day", count=2)
                    if ohlcv is not None and len(ohlcv) >= 2:
                        break
                except Exception as e:
                    self.logging.logger.debug(f"get_ohlcv error {coin_name}: {e}")
                time.sleep(0.2)

            if ohlcv is None or len(ohlcv) < 2:
                self.logging.logger.debug(f"skip standard_price (no ohlcv): {coin_name}")
                continue

            try:
                open_today = float(ohlcv.iloc[1, 0])
                high_yesterday = float(ohlcv.iloc[0, 1])
                low_yesterday = float(ohlcv.iloc[0, 2])
                standard = float(open_today + (high_yesterday - low_yesterday) * k)

                self.coin_info.loc[coin_name, "standard_price"] = standard
                self.coin_info.loc[coin_name, "open_today"] = open_today
                self.coin_info.loc[coin_name, "high_yesterday"] = high_yesterday
                self.coin_info.loc[coin_name, "low_yesterday"] = low_yesterday
            except Exception as e:
                self.logging.logger.debug(f"calc standard_price error {coin_name}: {e}")

            time.sleep(0.1)

    def routine(self):
        self.logging.logger.debug("def routine")
        while True:
            self.logging.logger.debug("while True")

            for coin_name in ["KRW-BTC", "KRW-ETH", "KRW-XRP", "KRW-ADA", "KRW-MATIC", "KRW-DOGE"]:
                self.logging.logger.debug(coin_name)
                # time.sleep(0.16)

                if time.localtime().tm_hour == 8 and time.localtime().tm_min > 58 and time.localtime().tm_sec > 58:
                    self.logging.logger.debug("def routine return")
                    return

                elif coin_name == "KRW-KRW" or coin_name == "KRW-BTT":
                    self.logging.logger.debug("%s / buy_pass / KRW-KRW or KRW-BTT" % coin_name)
                    continue

                else:
                    try:
                        now_price = pyupbit.get_current_price(coin_name)

                    except:
                        continue

                    else:
                        standard_price = float(self.coin_info.loc[[coin_name], ["standard_price"]].values[0][0])
                        whether_to_buy = str(self.coin_info.loc[[coin_name], ["whether_to_buy"]].values[0][0])

                        if (float(self.coin_info.loc[[coin_name], ['balance']].values[0][0])) > 0:
                            self.logging.logger.debug("%s / balance left" % coin_name)
                            continue

                        else:
                            if now_price >= standard_price and whether_to_buy == "X":
                                self.logging.logger.debug("%s / buy" % coin_name)
                                self.buy_coin(coin_name)
                                continue

                            else:
                                self.logging.logger.debug("%s / buy_pass / out of price range" % coin_name)
                                continue

    def buy_coin(self, coin_name):
        self.logging.logger.debug("def buy_coin")

        self.logging.logger.debug(self.upbit.buy_market_order(coin_name, 90000))

        time.sleep(0.1)

        temporary_asset_list = pandas.DataFrame(self.upbit.get_balances())
        temporary_asset_list.set_index(keys="currency", inplace=True)

        if coin_name[4:] in list(temporary_asset_list.index):
            self.coin_info.loc[[coin_name], ["balance"]] = self.upbit.get_balance(coin_name)
            self.coin_info.loc[[coin_name], ["whether_to_buy"]] = "O"
            avg_buy_price = float(temporary_asset_list.loc[[coin_name[4:]], ['avg_buy_price']].values[0][0])
            self.coin_info.loc[[coin_name], ["avg_buy_price"]] = avg_buy_price

            self.slack.send_msg("BUY / %s" % coin_name)

    def sell_coin(self, coin_name):
        self.logging.logger.debug("def sell_coin")

        balance = (float(self.coin_info.loc[[coin_name], ['balance']].values[0][0]))

        self.logging.logger.debug(self.upbit.sell_market_order(coin_name, balance))

        time.sleep(0.1)

        self.coin_info.loc[[coin_name], ["balance"]] = 0
        self.coin_info.loc[[coin_name], ["avg_buy_price"]] = 0

        self.slack.send_msg("SELL / %s" % coin_name)

    def bulk_sell(self):
        self.logging.logger.debug(("def bulk_sell"))

        balance_list = self.upbit.get_balances()

        for balance in balance_list:
            time.sleep(0.1)
            coin_name = 'KRW-' + balance.get("currency")
            if coin_name == "KRW-SLS" or coin_name == "KRW-VTHO" or coin_name == "KRW-SOLO":
                pass
            else:
                balance = balance.get('balance')
                self.logging.logger.debug(self.upbit.sell_market_order(coin_name, balance))

    def ensure_row(self, coin_name: str):
        """coin_name 행이 없으면 기본값으로 생성"""
        if coin_name not in self.coin_info.index:
            self.coin_info.loc[coin_name] = {
                "balance": 0.0, "standard_price": 0.0, "open_today": 0.0,
                "high_yesterday": 0.0, "low_yesterday": 0.0, "whether_to_buy": "X"
            }

    def to_float(self, v):
        """업비트가 문자열로 주는 숫자를 float로 안전 변환"""
        try:
            if v is None or v == "":
                return 0.0
            return float(v)
        except Exception:
            return 0.0





























########################
if __name__ == "__main__":
    volatility_main = Volatility_main()
####################







