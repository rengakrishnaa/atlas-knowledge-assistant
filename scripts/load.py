"""Run locust -f scripts/load.py --host http://127.0.0.1:8080 against a disposable demo."""

from locust import HttpUser, between, task


class Reader(HttpUser):
    wait_time = between(3, 7)

    def on_start(self):
        r = self.client.post(
            "/api/auth/login",
            json={"slug": "acme", "email": "demo@acme.test", "password": "atlas-demo-2026"},
        )
        self.headers = {"Authorization": "Bearer " + r.json()["token"]}

    @task
    def search(self):
        with self.client.post(
            "/api/ask",
            json={"question": "When are travel expenses due?"},
            headers=self.headers,
            catch_response=True,
        ) as r:
            if r.status_code != 200 or not r.json().get("refs"):
                r.failure("No supported answer")
