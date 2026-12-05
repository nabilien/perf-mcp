import base64
import json
from datetime import datetime

from locust import HttpUser, task, between
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives import serialization


PASSWORD = "Policy001*$*"
LOGIN = "Test_Monitoring"


def rsa_encrypt(public_key_b64, plaintext):
    der = base64.b64decode(public_key_b64)

    key = serialization.load_der_public_key(der)

    encrypted = key.encrypt(
        plaintext.encode(),
        padding.PKCS1v15()
    )

    return base64.b64encode(encrypted).decode()


class PowerCardUser(HttpUser):

    wait_time = between(1, 2)

    host = "https://10.80.16.10:9443"

    def on_start(self):

        self.token = ""
        self.public_key = ""

        headers = {
            "Accept-Encoding": "identity"
        }

        print("\n" + "=" * 80)
        print("STEP 1 : OPEN POWERCARD")
        print("=" * 80)

        r = self.client.get(
            "/PowerCardv35/",
            headers=headers,
            verify=False,
            name="init_page"
        )

        print(f"STATUS : {r.status_code}")
        print(f"URL    : {r.url}")

        print("\n" + "=" * 80)
        print("STEP 2 : GET SESSION KEY")
        print("=" * 80)

        with self.client.post(
            "/v3_31-web/rest/compliance/getSessionKey",
            headers=headers,
            verify=False,
            catch_response=True,
            name="getSessionKey"
        ) as r:

            print(f"STATUS : {r.status_code}")
            print(f"URL    : {r.url}")

            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                raise Exception(
                    f"getSessionKey failed : HTTP {r.status_code}"
                )

            try:

                raw_text = r.text

                # Suppression du préfixe PowerCARD
                if raw_text.startswith(")]}',"):
                    raw_text = raw_text[5:]

                # JSON principal
                data = json.loads(raw_text)

                if data.get("EXCEPTION"):
                    raise Exception(
                        f"PowerCARD Exception : {data}"
                    )

                # RESULT contient un JSON sous forme de chaîne
                result_data = json.loads(data["RESULT"])

                self.token = result_data["token"]
                self.public_key = result_data["clientPublicKey"]

                print(f"TOKEN = {self.token}")
                print(f"PUBLIC KEY LENGTH = {len(self.public_key)}")

                r.success()

            except Exception as e:

                print("\n" + "=" * 80)
                print("PARSE ERROR")
                print("=" * 80)
                print(r.text[:3000])

                r.failure(
                    f"Parse error : {str(e)}"
                )

                raise Exception(
                    f"Parse error : {str(e)}"
                )

    @task
    def login_powercard(self):

        if not self.public_key:
            print("No public key available")
            return

        login_date = datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S.%f"
        )[:-3]

        auth_bean = {
            "token": self.token,
            "login": LOGIN,
            "userLocale": "en_US",
            "defaultLocale": "en_US",
            "pass": rsa_encrypt(
                self.public_key,
                PASSWORD
            ),
            "loginDate": login_date,
            "clientPublicKey": self.public_key
        }

        with self.client.post(
            "/v3_31-web/rest/compliance/login",
            data={
                "authBeanStr": json.dumps(auth_bean)
            },
            headers={
                "Accept-Encoding": "identity",
                "Content-Type": "application/x-www-form-urlencoded"
            },
            verify=False,
            catch_response=True,
            name="login_powercard"
        ) as r:

            print("\n" + "=" * 80)
            print("LOGIN RESPONSE")
            print("=" * 80)

            print(f"STATUS : {r.status_code}")
            print(f"URL    : {r.url}")

            print("\nBODY :")
            print(r.text[:3000])

            if r.status_code != 200:
                r.failure(
                    f"Login failed : {r.status_code}"
                )
            else:
                r.success()