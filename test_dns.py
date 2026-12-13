import dns.resolver

resolver = dns.resolver.Resolver()
resolver.nameservers = ["8.8.8.8"]
resolver.timeout = 5
resolver.lifetime = 10

domain = "_mongodb._tcp.cluster0.uomkgwo.mongodb.net"

try:
    answers = resolver.resolve(domain, "SRV")

    for answer in answers:
        print(answer)

except Exception as error:
    print("Ошибка DNS:", error)