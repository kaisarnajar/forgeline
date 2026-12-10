import truststore

truststore.inject_into_ssl()  # trust the OS's certificates too (e.g. a company proxy's), not only certifi's
