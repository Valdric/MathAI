"""
Module 22 — Golden Testset Evaluasi RAG MathAI (Matematika SMA Kelas 10–12)
"""

MATHAI_EVAL_TESTSET = [
    {
        "question": "Jelaskan sifat perkalian dan pembagian bilangan berpangkat eksponen",
        "must_contain": ["eksponen", "pangkat"],
    },
    {
        "question": "Apa rumus suku ke-n dan jumlah n suku pertama barisan aritmetika?",
        "must_contain": ["aritmetika", "suku"],
    },
    {
        "question": "Bagaimana rumus perkalian titik dot product dan panjang vektor?",
        "must_contain": ["vektor", "panjang"],
    },
    {
        "question": "Sebutkan aturan sinus dan cosinus pada segitiga trigonometri",
        "must_contain": ["sinus", "cosinus", "segitiga"],
    },
    {
        "question": "Bagaimana cara menentukan determinan dan invers matriks ordo 2x2?",
        "must_contain": ["determinan", "invers", "matriks"],
    },
    {
        "question": "Jelaskan fungsi komposisi (f o g)(x) dan cara mencari fungsi invers",
        "must_contain": ["komposisi", "invers", "fungsi"],
    },
    {
        "question": "Apa bunyi Teorema Sisa dan Teorema Faktor pada polinomial suku banyak?",
        "must_contain": ["teorema", "sisa", "polinomial"],
    },
    {
        "question": "Jelaskan rumus persamaan lingkaran dan garis singgung lingkaran",
        "must_contain": ["lingkaran", "singgung"],
    },
    {
        "question": "Bagaimana cara menyelesaikan limit fungsi aljabar dan trigonometri?",
        "must_contain": ["limit", "fungsi"],
    },
    {
        "question": "Jelaskan aplikasi turunan fungsi untuk menentukan nilai stasioner maksimum minimum",
        "must_contain": ["turunan", "stasioner"],
    },
    {
        "question": "Bagaimana menghitung integral tak tentu dan integral tentu untuk luas daerah?",
        "must_contain": ["integral", "luas"],
    },
    {
        "question": "Jelaskan perbedaan permutasi dan kombinasi dalam kaidah pencacahan peluang",
        "must_contain": ["permutasi", "kombinasi"],
    },
]

# Alias standar Module 22 agar import `from app.eval_testset import QA_TESTSET` kompatibel
QA_TESTSET = MATHAI_EVAL_TESTSET
