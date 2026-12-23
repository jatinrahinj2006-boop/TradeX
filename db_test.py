import getpass
import psycopg

password = getpass.getpass("Enter PostgreSQL password: ")

try:
    with psycopg.connect(
        host="localhost",
        port=5432,
        dbname="backend_db",
        user="postgres",
        password=password
    ) as connection:

        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database();")
            result = cursor.fetchone()

            print("Database connected successfully!")
            print("Database name:", result[0])

except psycopg.Error as error:
    print("Connection failed:", error)