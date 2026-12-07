FROM python:3.11-slim

# Образ python:3.11-slim содержит openssl — используем его для подготовки
# сертификата до старта nginx и api.
COPY gen.sh /gen.sh
# sed — страховка от CRLF в рабочей копии Windows
RUN chmod +x /gen.sh && sed -i 's/\r$//' /gen.sh

ENTRYPOINT ["/gen.sh"]
