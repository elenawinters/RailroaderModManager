# 2020-2026 ElenaBerry
import logging
import httpx

log = logging.getLogger(__name__)

class Client:
    def __init__(self, url, timeout=5, stream=False, **kwargs):
        self.timeout = timeout
        self.kwargs = kwargs
        self.stream = stream
        self.url = url

    def post(self, json):
        try:
            with httpx.Client() as client:
                client.post(url=self.url, json=dict(json), timeout=self.timeout, **self.kwargs)
        except httpx._exceptions.WriteError:
            log.error(f'{self.url} Write Error')
        except httpx._exceptions.ConnectTimeout:
            log.error(f'{self.url} Connect Timeout')
        except httpx._exceptions.ReadTimeout:
            log.error(f'{self.url} Read Timeout')
        except Exception as exc:
            log.exception(exc)

    def get(self):
        try:
            with httpx.Client() as client:
                if self.stream:
                    r = client.stream("GET", url=self.url, timeout=self.timeout, **self.kwargs)
                else:
                    r = client.get(url=self.url, timeout=self.timeout, **self.kwargs)
            return r
        except httpx._exceptions.ConnectTimeout:
            log.error(f'{self.url} Connect Timeout')
        except httpx._exceptions.ReadTimeout:
            log.error(f'{self.url} Read Timeout')
        except Exception as exc:
            log.exception(exc)
        return None

    async def async_post(self, json):
        try:
            async with httpx.AsyncClient() as client:
                await client.post(url=self.url, json=dict(json), timeout=self.timeout, **self.kwargs)
        except httpx._exceptions.WriteError:
            log.error(f'{self.url} Write Error')
        except httpx._exceptions.ConnectTimeout:
            log.error(f'{self.url} Connect Timeout')
        except httpx._exceptions.ReadTimeout:
            log.error(f'{self.url} Read Timeout')
        except Exception as exc:
            log.exception(exc)

    async def async_get(self):
        try:
            async with httpx.AsyncClient() as client:
                if self.stream:
                    r = await client.stream("GET", url=self.url, timeout=self.timeout, **self.kwargs)
                else:
                    r = await client.get(url=self.url, timeout=self.timeout, **self.kwargs)
            return r
        except httpx._exceptions.ConnectTimeout:
            log.error(f'{self.url} Connect Timeout')
        except httpx._exceptions.ReadTimeout:
            log.error(f'{self.url} Read Timeout')
        except Exception as exc:
            log.exception(exc)
        return None


Request = Client