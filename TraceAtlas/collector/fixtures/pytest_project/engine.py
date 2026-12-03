LIMIT = 10


def choose(number):
    if number < 0:
        return -number
    return number + 1


def dispatch(client, number):
    return client(choose(number))
