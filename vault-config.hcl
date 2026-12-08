# ВРЕМЕННО: TLS отключён (tls_disable) — сертификат ещё не выдан контуром.
# Когда появятся certs/server.crt + certs/server.key, вернуть TLS:
#   listener "tcp" {
#     address = "0.0.0.0:8200"
#     tls_cert_file = "/vault/certs/server.crt"
#     tls_key_file  = "/vault/certs/server.key"
#     tls_min_version = "tls12"
#   }
#   api_addr = "https://vault:8200"
#   cluster_addr = "https://vault:8201"

storage "raft" {
  path = "/vault/data"
  node_id = "node1"
}

listener "tcp" {
  address = "0.0.0.0:8200"
  tls_disable = true
}

api_addr = "http://vault:8200"

# Raft требует адрес кластера (один узел — сам на себя)
cluster_addr = "http://vault:8201"

disable_mlock = false
ui = false
