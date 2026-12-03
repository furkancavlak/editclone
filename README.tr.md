# editmetry

Claude'a bitmiş bir video göster. Her kareyi izler, editörün nasıl kurguladığını çözer ve bunu kendi kaydına uygulayabileceğin bir tarz olarak saklar. 10-15 saniyelik bir kesit gösterirsen yalnız o efekti öğrenir.

Durum: yapım aşamasında. Henüz kullanıma hazır değil.

## Ne yapacak

1. **Editör öğren.** Bir editörün bir ya da birkaç bitmiş videosunu ver. Ajanlar her kareye bakar; her kesimi, yakınlaşmayı, altyazıyı ve efekti kanıt kareleriyle yazar; tekrar edeni tarz dosyasına ve kural kitabına çevirir. Ne kadar görüntü, o kadar iyi tarz.
2. **Efekt öğren.** Kısa bir kesit ver. Ajanlar o tek efekti parçalarına ayırır, kodla yeniden çizer, çizimi kesitle kare kare kıyaslar; efekt başka yazı, renk ve görüntüyle de çalışıyorsa kütüphaneye alır.
3. **Kütüphane.** Kendi diskinde iki raf: Editörler ve Efektler. Tek bir yerel sayfa neyin öğrenildiğini ve hangi karelerden öğrenildiğini gösterir.
4. **Uygula.** Kendi kaydın için bir editör (ve efektler) seç. Bir ajan kurguyu kural kitabından planlar; motor her kareyi hesaplayıp çıkarır: görüntü ve ses FFmpeg, grafik HyperFrames.

## Neye ihtiyaç var, açıkça

- Kod ücretsiz ve açık kaynak. Bizim ücretli katmanımız, anahtarımız ya da hesabımız yok.
- Öğrenme ve planlama Claude Code içinde Claude ile yapılır; yani kendi Claude aboneliğin gerekir ve her kareyi izlemek limitinden gerçek bir pay yer (30 fps'lik bir dakika 1.800 karedir).
- Kendi bilgisayarında çalışır. Öğrendiğin videolar bilgisayarından çıkmaz, kütüphane kaydına kopyalanmaz.
- Her efekt yeniden çizilemez. Yazı hareketi, geçiş, yakınlaşma, katmanlı derinlik çizilir; kişiyi arka plandan ayırma, özel 3B model, duman çizilemez ve kütüphane bunu saklamadan söyler.

Lisans: MIT.
