> **Kullanım şartı:** Kullanmak, kodu alıp geliştirmek ve üstüne kendi işini yapmak serbest. Alıp "ben yaptım"
> diye sahiplenmek, kendi sisteminmiş gibi tanıtmak yasak. Video çekerken ya da paylaşırken kaynağı göster:
> EditClone, Furkan Cavlak, https://github.com/furkancavlak/editclone (ayrıntı `LICENSE` dosyasında).

# EditClone

**Kurulum: Claude'a söyle** (terminaldeki Claude Code, VS Code eklentisi ya da masaüstü uygulaması):

```
https://github.com/furkancavlak/editclone kur
```

Claude depoyu indirir ve her şeyi kendisi kurar; terminal açman gerekmez. (Claude: [INSTALL.md](INSTALL.md) dosyasını izle.)

Claude'a bitmiş bir video göster. Her kareyi izler, editörün nasıl kurguladığını çözer, editörün efektlerini kendi koduyla yeniden çizer ve bunları senin kendi kaydına uygular.

editclone bir Claude Code skill'i ve kendini kuran küçük bir motordur. Zekâ, Claude Code içinde çalıştırdığın modellerdedir; motor onların bakacağı şeyi hazırlar, yazdıklarını denetler ve sonucu çıkarır. Motor hiçbir zaman modeli kendisi çağırmaz.

## Durum (Aralık 2026)

Erken aşamada, ama döngünün tamamı gerçek görüntüde bir kez çalıştı:

- Bir editörün 29 saniyelik dikey reel'i (874 kare) dört izleyici ajan tarafından kare kare izlendi (85 olay yazıldı, her biri onu kanıtlayan karelerle).
- Beş efekt parçalarına ayrılıp kendi kodumuzla yeniden çizildi (her blok değişiminde sıcak ışık sızması, her konuşan kafa girişinde açılarak oturan yakınlaşma ve onun tersi olan itme, iki boylu altyazı, konuşmacının kartta durduğu liste sayfası, yol metaforu sayfası). Sahibi her birini orijinalle yan yana kıyaslayıp onayladı.
- Ardından `editclone apply`, reel'i sahibinin ham kaydından yalnız bu beş efektle yeniden kurdu. Sonuç, yerine geçtiği elle kurulmuş kompozisyonla kare kare aynı.

O günden beri planlayıcı brifi hiçbir editörün zevkini taşımıyor: her zevk kararı seçilen editörün profilinden okunuyor (`editclone brief --editor ID`) ve her video için editörü sahibi seçiyor. Bu ayrım yapay, tam ters bir editörle (siyah-beyaz, sert kesme) test edildi; ikinci gerçek bir editör henüz öğrenilmedi.

Bu, bir editör ve bir video. Şimdiye kadar öğrenilen her kural `candidate` (aday) ya da `observation` (tek gözlem); doğrulanmış alışkanlık değil.

## Bugün ne çalışıyor

| Adım | Komut | Ne yapar |
|---|---|---|
| Hazırla | `editclone prepare <video> --out WORK` | her kare etiketli şeritlerde, fark şeritleri, genel bakış, izleyicilere parçalar; zamanlı kelimeler |
| Yakından bak | `editclone frames WORK --range A-B [--roi]` | bir aralığın tam boy kareleri |
| Birleştir | `editclone collate WORK` | izleyicilerin notlarını tek zaman çizelgesinde birleştirir, ölçülen kesme, hareket ve yazıyla karşılaştırır |
| Denetle | `editclone verify <dosya ya da kayıt>` | bir ajanın yazdığı her şeyi denetler |
| Kütüphane | `editclone library list / check / export` | Editörler ve Efektler rafları; klasör verilmeyen `check` bütün kütüphaneyi denetler; `export` kaydı referansın görüntüleri olmadan kopyalar |
| Uygula | `editclone apply apply-plan.json --out OUT` | kaydı zaman haritasıyla keser, öğrenilen efektleri karelere ya da kelimelere yerleştirir, sahibin tercihlerini üstüne uygular, `final.mp4` ve kare kare kayıt çıkarır |
| Kıyasla | `editclone sbs A B --out FILE [--diff]` | etiketli ve kare numaralı yan yana video, istenirse fark paneli |
| Ses | `editclone voice prepare <kayıt> --out DIR` · `voice manual DIR` · `voice apply DIR` | kaydın kelimeleri parça parça (her alınış), tekrarlar ve gizli baştan almalar bulunur ve gözden geçirilir, kesilmiş seste tekrar kapısı, dinleme sayfası, sonra `apply` için tutulan aralıklar |
| Brif | `editclone brief --editor ID --out FILE` | seçilen TEK editörün zevki (düşünme sırası, yüzeyler, bütçe, alfabe, görsel tarzı, kontroller, asla yapmadıkları, kurallar, kullanılabilir efektler) planlayıcıya; planlayıcı brifinin kendisinde hiçbir editörün zevki yok |
| Doktor | `editclone doctor` | bu bilgisayar hazır mı: paketler, FFmpeg filtreleri, Node ve HyperFrames, konuşma ve OCR modelleri, GPU, kütüphane; eksik olan her şey için çalıştırılacak komutu söyler |
| Kapılar | `editclone gates final.mp4` | siyah, boş ve donmuş aralıklar; ses düzeyi (-14 LUFS, gerçek tepe); ses/görüntü senkronu; çok küçük (1080 kısa kenarda 30 px altı) ya da telefon genişliğinde okunmayan yazı. Kalan kapı 1 ile çıkar; çalışamayan kapı ATLANDI (SKIPPED) der ve asla geçti sayılmaz |

Ajanları skill (`skill/SKILL.md`) yönetir: izleyiciler (`skill/references/watcher.md`), efekt kurucular (`skill/references/effect-builder.md`) ve uygulama planlayıcısı (`skill/references/apply-planner.md`). Hangi modelin ne yapacağı kodda değil, `skill/models.json` dosyasında yazar (`watch`, `interpret`, `final`). Her şeyin uyduğu kural: **koşulun görülmediği yerde hiçbir şey yapma.**

Eski sayısal yol (`measure`, `card`, `plan --auto`, `render`, `check`) hâlâ çalışır; ajanlara harita ve çapraz kontrol verir.

## Ne nerede çalışır, maliyeti ne

| Senin bilgisayarında (ücretsiz, açık kaynak, hesap yok) | Claude'da (kendi aboneliğin) |
|---|---|
| Motor: `prepare`, `frames`, `collate`, `verify`, `library`, `brief`, `voice`, `apply`, `sbs`, `gates`, `doctor`. FFmpeg, yerel Whisper (faster-whisper), HyperFrames (Node), isteğe bağlı EasyOCR ve DeepFilterNet. | Skill'in ajanları: her kareye bakan izleyiciler, zaman çizelgesini kurala çeviren yorumcu, efekti yeniden çizen kurucular, kurguyu yazan planlayıcı, ses kesimini gözden geçiren denetçi. |

**Claude Code'lu bir Claude aboneliği gerekir** (ajanlar onunla çalışır). EditClone'un ücretli sürümü, anahtarı ya da sunucusu yok; motor hiçbir zaman model çağırmaz. Videolar, kareler ve ses diskinde kalır; ajanlar hazırlanan şeritleri Claude Code üzerinden, ona gösterdiğin herhangi bir dosya gibi okur.

Yukarıdaki reel'de ölçülen:

- 29 sn'lik bir reel'i Opus izleyicilerle izlemek: yaklaşık 1,5-2 milyon token.
- Bir efekti öğrenmek (parçalama, yeniden çizme, kıyas turları, genelleme denetimi): yaklaşık 200.000-500.000 token.
- Yeni bir kayda uygulamak (ses denetimi, sahne planı, kurgu, kontrol): öğrenmekten çok daha az; henüz tam ölçülmedi.

Pahalı kısım öğrenmedir ve editör başına bir kez olur; öğrenilmiş editör her yeni kayıtta yeniden kullanılır.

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

Herhangi bir Claude Code'da (terminal, VS Code eklentisi, masaüstü uygulaması) Claude'a söyle:

```
https://github.com/furkancavlak/editclone kur
```

(İngilizcesi de olur: "install https://github.com/furkancavlak/editclone". Adres yerine yerel bir klasör ya da `.bundle` dosyası da aynı çalışır.) Claude [INSTALL.md](INSTALL.md) dosyasını izler: depoyu `~/editclone` klasörüne indirir, skill'i motorun tam yolu içine yazılmış olarak `~/.claude/skills/editclone/` altına kopyalar ve kurulumu arka planda çalıştırır (yaklaşık 2,5 GB indirme, 4-5 GB disk, bağlantıya göre 15-45 dakika, bir kez; NVIDIA GPU varsa ~1,1 GB daha). Terminal açman gerekmez. Bir sistem aracı senin iznini isterse (örneğin Linux'ta git ya da FFmpeg), Claude sana çalıştıracağın tek komutu gösterir.

Sonra Claude'a kendi cümlenle söyle: "bu bitmiş videolardan editörü öğren: ...", "ham kaydımı <editör adı> ile editle". Güncellemek için: "EditClone'u güncelle" (Claude klasörü günceller ve kurulumu yeniden çalıştırır).

Kurulumun bilgisayara koydukları: `~/.editclone/` altında motorun Python ortamı (Node.js yoksa ya da eskiyse taşınabilir Node da oraya), FFmpeg yoksa winget (Windows) ya da Homebrew (macOS) ile, HyperFrames ve başsız Chrome'u, Hugging Face önbelleğine konuşma modeli (faster-whisper large-v3-turbo), yazı kapısı için OCR ağırlıkları ve `~/editclone-library` altında kütüphanen. Konuşma, NVIDIA GPU'da yalnız orada bir deneme yazıya dökme çalışırsa koşar; yoksa işlemcide (aynı kelimeler, daha yavaş). `editclone where` bütün yolları gösterir; `editclone setup` her zaman yeniden çalıştırılabilir ve var olanı atlar.

Depo gizliyken indirmek için depoya git erişimin gerekir (örneğin `gh auth login`).

**Ya da eklenti olarak** (`/plugin` komutunun olduğu yerde, örneğin terminaldeki Claude Code; VS Code eklentisinde yok): `/plugin marketplace add furkancavlak/editclone`, sonra `/plugin install editclone@editclone`; kabuktan: `claude plugin marketplace add furkancavlak/editclone` ve `claude plugin install editclone@editclone`. İkisinden birini kullan, ikisini birden değil.

**Kodu dosyayla taşımak** (GitHub'a ağ yoksa): `python scripts/bundle.py editclone.bundle` varsayılan dalı olan bir bundle yazar ve klonlandığını kanıtlar; öbür bilgisayarda Claude'a "<editclone.bundle yolu> kur" de.

## Geliştirici kurulumu (katkı verenler)

1. **Python 3.12** (testler 3.12'de koşuyor; hızlı testler ikinci bir bilgisayarda 3.14'te de geçti). **Node.js 22.19 ya da üstü.** PATH'te **FFmpeg**, "full" sürüm (libx264, loudnorm, ebur128 ile; drawtext varsa kullanılır).
2. Kodu al ve kendi ortamına kur (boşluklu ve Türkçe harfli yollar sorun değil):
   ```
   git clone <bu depo> editclone
   cd editclone
   python -m venv .venv          (Windows'ta birden çok Python varsa: py -3.12 -m venv .venv)
   .venv/Scripts/activate        (Windows)   |   source .venv/bin/activate   (macOS, Linux)
   pip install -e .[dev]
   npm install
   ```
   İsteğe bağlı: `pip install -e .[ocr]` (yazı kapısı; EasyOCR ve PyTorch, büyük) ve `pip install -e .[loudness]`.
3. **Konuşma modeli, bir kez.** Motor hiçbir şey indirmez (yalnız `editclone setup` indirir). Whisper modelini Hugging Face önbelleğine kendin çek:
   `python -c "from faster_whisper import WhisperModel; WhisperModel('large-v3-turbo')"`. NVIDIA GPU yoksa işlemcide (int8) çalışır: daha yavaş, aynı kelimeler.
4. **Denetle:** `editclone doctor`. Her `MISSING` satırı ne çalıştırılacağını söyler. Son satır `RESULT: READY` olmalı.
5. **Skill:** klasörü bir oturumluk eklenti olarak yükle: `claude --plugin-dir <klasör>`. İçindeki `bin/editclone` başlatıcısı `~/.editclone` altındaki kullanıcı ortamını kullanır (bir kez `bin/editclone setup --no-install-skill` çalıştır; motoru bu klasörden düzenlenebilir kurar; `--no-install-skill` olmadan skill'i düz kurulumdaki gibi `~/.claude/skills/` altına da kopyalar); `.venv` testler için senin kalır.
6. **Testler (isteğe bağlı):** `python -m pytest -m "not slow"` (hızlı), `python -m pytest` (hepsi, render'lar dahil).
7. **Eklenti dosyaları:** `.claude-plugin/plugin.json` ve `.claude-plugin/marketplace.json`; `claude plugin validate .` ile denetle. Kurulum `scripts/bootstrap.py` (yalnız standart kütüphane; düz klonda skill'i de kurar, bkz. `INSTALL.md`), başlatıcı `bin/editclone` ve `bin/editclone.cmd` arkasındaki `scripts/launch.py`. Ürün adı geçici: `docs/RENAME.md` adın geçtiği her yeri listeler.

Ayarlar, hepsi isteğe bağlı: `EDITCLONE_HOME` (kullanıcı ortamı klasörü; varsayılan `~/.editclone`), `EDITCLONE_LIBRARY` (kütüphane klasörü; varsayılan `~/editclone-library`), `EDITCLONE_CACHE`, `EDITCLONE_FFMPEG` / `EDITCLONE_FFPROBE` / `EDITCLONE_NODE`, `EDITCLONE_HYPERFRAMES`, ses zinciri ayarları. `EDITCLONE_REPO` ayarlanmak zorunda değil: motor tarifleri bu klasöre kendisi yönlendirir.

Sözleşmeler: `docs/contracts.md` ve `schemas/`.

## Lisans

Bu deponun kendi kodu, MIT lisansına bir atıf şartı eklenmiş hâliyle dağıtılır. Kullanmak, değiştirmek, geliştirmek
ve üstüne yeni iş yapmak serbesttir. Depoyu ya da ondan türeyen bir işi kendi yaptığın bir sistem gibi sunmak
yasaktır; videoda, gönderide ya da depoda paylaşırken kaynak gösterilir. Tam metin `LICENSE` dosyasında.

Üçüncü taraf parçalar: `THIRD_PARTY_NOTICES.md`.
