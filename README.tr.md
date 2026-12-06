# editmetry

Claude'a bitmiş bir video göster. Her kareyi izler, editörün nasıl kurguladığını çözer, editörün efektlerini kendi koduyla yeniden çizer ve bunları senin kendi kaydına uygular.

editmetry bir Claude Code skill'i ve küçük bir motordan oluşur. Zekâ, Claude Code içinde çalıştırdığın modellerdedir; motor onların bakacağı şeyi hazırlar, yazdıklarını denetler ve sonucu çıkarır. Motor hiçbir zaman modeli kendisi çağırmaz.

## Durum (Aralık 2026)

Erken aşamada, ama döngünün tamamı gerçek görüntüde bir kez çalıştı:

- Bir editörün 29 saniyelik dikey reel'i (874 kare) dört izleyici ajan tarafından kare kare izlendi (85 olay yazıldı, her biri onu kanıtlayan karelerle).
- Beş efekt parçalarına ayrılıp kendi kodumuzla yeniden çizildi (her blok değişiminde sıcak ışık sızması, her konuşan kafa girişinde açılarak oturan yakınlaşma ve onun tersi olan itme, iki boylu altyazı, konuşmacının kartta durduğu liste sayfası, yol metaforu sayfası). Sahibi her birini orijinalle yan yana kıyaslayıp onayladı.
- Ardından `editmetry apply`, reel'i sahibinin ham kaydından yalnız bu beş efektle yeniden kurdu. Sonuç, yerine geçtiği elle kurulmuş kompozisyonla kare kare aynı.

Bu, bir editör ve bir video. Şimdiye kadar öğrenilen her kural `candidate` (aday) ya da `observation` (tek gözlem); doğrulanmış alışkanlık değil.

## Bugün ne çalışıyor

| Adım | Komut | Ne yapar |
|---|---|---|
| Hazırla | `editmetry prepare <video> --out WORK` | her kare etiketli şeritlerde, fark şeritleri, genel bakış, izleyicilere parçalar; zamanlı kelimeler |
| Yakından bak | `editmetry frames WORK --range A-B [--roi]` | bir aralığın tam boy kareleri |
| Birleştir | `editmetry collate WORK` | izleyicilerin notlarını tek zaman çizelgesinde birleştirir, ölçülen kesme, hareket ve yazıyla karşılaştırır |
| Denetle | `editmetry verify <dosya ya da kayıt>` | bir ajanın yazdığı her şeyi denetler |
| Kütüphane | `editmetry library list / check / export` | Editörler ve Efektler rafları; klasör verilmeyen `check` bütün kütüphaneyi denetler; `export` kaydı referansın görüntüleri olmadan kopyalar |
| Uygula | `editmetry apply apply-plan.json --out OUT` | kaydı zaman haritasıyla keser, öğrenilen efektleri karelere ya da kelimelere yerleştirir, sahibin tercihlerini üstüne uygular, `final.mp4` ve kare kare kayıt çıkarır |
| Kıyasla | `editmetry sbs A B --out FILE [--diff]` | etiketli ve kare numaralı yan yana video, istenirse fark paneli |
| Ses | `editmetry voice prepare <kayıt> --out DIR` · `voice manual DIR` · `voice apply DIR` | kaydın kelimeleri parça parça (her alınış), tekrarlar ve gizli baştan almalar bulunur ve gözden geçirilir, kesilmiş seste tekrar kapısı, dinleme sayfası, sonra `apply` için tutulan aralıklar |
| Kapılar | `editmetry gates final.mp4` | siyah, boş ve donmuş aralıklar; ses düzeyi (-14 LUFS, gerçek tepe); ses/görüntü senkronu; telefon genişliğinde okunmayan yazı. Kalan kapı 1 ile çıkar; çalışamayan kapı ATLANDI (SKIPPED) der ve asla geçti sayılmaz |

Ajanları skill (`skill/SKILL.md`) yönetir: izleyiciler (`skill/references/watcher.md`), efekt kurucular (`skill/references/effect-builder.md`) ve uygulama planlayıcısı (`skill/references/apply-planner.md`). Hangi modelin ne yapacağı kodda değil, `skill/models.json` dosyasında yazar (`watch`, `interpret`, `final`). Her şeyin uyduğu kural: **koşulun görülmediği yerde hiçbir şey yapma.**

Eski sayısal yol (`measure`, `card`, `plan --auto`, `render`, `check`) hâlâ çalışır; ajanlara harita ve çapraz kontrol verir.

## Maliyeti

Yukarıdaki reel üzerinde ölçüldü:

- 29 saniyelik bir reel'i Opus izleyicilerle izlemek: yaklaşık 1,5-2 milyon token.
- Bir efekti öğrenmek (parçalara ayırma, yeniden çizme, kıyas turları, genelleme denemesi): yaklaşık 200.000-500.000 token.

Claude Code ile kendi Claude aboneliğin gerekir; ajanlar onunla çalışır. Kod ücretsiz ve açık kaynak; bizim ücretli katmanımız, anahtarımız ya da hesabımız yok. Her şey kendi bilgisayarında çalışır.

## Henüz yapamadıkları

- **Editörün hiç görmediği bir kaydı kendi başına planlamak.** Bugün uygulama planını planlayıcı ajan kurallardan yazar, motor denetleyip çıkarır; `rules.json`'dan yeni bir kayıt için bu yardım olmadan plan çıkarmak sıradaki adım ve reel dışında denenmedi.
- **Editörün konuşmayı nereden kestiğini öğrenmek.** Bunun için aynı kaydın kesilmemiş hamı ve editörün final'i gerekir. Öğrendiğimiz reel editöre gitmeden önce kesilmişti, bu yüzden henüz kesme kuralı yok.
- **Editörün yazı tipini kullanmak.** Yeniden çizimler açık lisanslı yazı tipi (Inter) kullanır; yazı orijinale yakındır ama aynı yazı tipi değildir.
- **Duymak.** İzleyiciler kelimeleri ve ses vuruşlarının zamanını okur; hangi müzik ya da ses efektinin kullanıldığı öğrenilmez.
- **Her şeyi yeniden çizmek.** Yazı hareketi, geçiş, yakınlaşma, ışık sızması, sayfalar ve katmanlı derinlik çizilir; kişiyi arka plandan ayırma, özel 3B model, duman çizilemez ve kütüphane bunu söyler (`not_reproducible`).
- **Uygularken görüntünün sırasını değiştirmek.** Tutulan aralıklar kaydın sırasını izlemeli.

## Gizlilik

Öğrendiğin videolar bilgisayarından çıkmaz. Bir kütüphane kaydı açıklamalar, kurallar ve kendi yeniden çizdiğimiz tarifleri tutar. Referansın kareleri yalnız kaydın `evidence/` ve `compare/` klasörlerinde durur; her denetim onları atlar, `library export` onları dışarıda bırakır.

## Kurulum

Python 3.12 (`pip install -e .[dev]`), Node.js (`npm install`, HyperFrames için) ve PATH'te FFmpeg. Claude Code skill'i olarak kullanmak için `skill/` klasörünü `~/.claude/skills/editmetry/` altına kopyala ya da bağla, motoru bu klasörden çalıştır. Sözleşmeler: `docs/contracts.md` ve `schemas/`.

## Lisans

MIT. `LICENSE` ve `THIRD_PARTY_NOTICES.md` dosyalarına bak.
