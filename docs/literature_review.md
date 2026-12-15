# Обзор литературы по p-bit и проверка новизны гипотезы E2

Версия 1, 2026-12-12. Поиск: веб-поиск по arXiv, Nature, APS, IEEE, MDPI, ResearchGate,
полные тексты открывались через arXiv/Nature. Google Scholar и платные полные тексты IEEE
напрямую недоступны, поэтому поиск сильный, но **не исчерпывающий**.

Обозначения статуса источника:
- **[ПТ]** — открыт полный текст, нужные места проверены (цитаты и формулы ниже взяты оттуда);
- **[А]** — прочитаны только аннотация или страница журнала;
- **[П]** — по памяти и общеизвестным ссылкам, в этой сессии не открывался. Выходные данные стоит сверить.

---

## 1. Короткий ответ: делал ли кто-то E2

**Нет, в том виде, как E2 сформулирована (аппаратное измерение D_KL по полному распределению
бестактовой аналоговой сети p-битов как функции t_d/τ и I₀ с подгонкой степенного закона),
такой работы я не нашёл.** Но формулировка «количественного закона никто не мерил, условие
сформулировано качественно» в `experiment_design.md` **слишком сильная** и в таком виде
рецензент её не пропустит. Что уже есть:

1. **Теория уже есть, и она очень близка.** Zhang, Gibeault, Daniels, Talatchian, Ebels,
   Madhavan, Stiles (NIST + SPINTEC), *Stochastic Ising networks with asymmetric and
   time-delayed interactions*, arXiv:2607.15215 (v1 17.07.2026, v2 05.11.2026) **[ПТ]**.
   Модель: стохастические изинговские спины (мотивированы связанными суперпарамагнитными
   МТП) с задержкой связи t_d. Для двух спинов дана **точная** формула равновременной
   корреляции как функции задержки (их ур. 10):
   ```
   ρ₁₂ = sinh J̄ / [ cosh(2λ⁰t_d)·cosh J̄ + sinh(2λ⁰t_d)·cosh ΔJ ]
   ```
   где λ⁰ — собственная частота переключений (≈ 1/τ), P(s₁s₂) = ¼(1 + ρ₁₂ s₁s₂).
   При t_d = 0 и симметричной связи получается Больцман, ρ = tanh J. Пять спинов —
   Монте-Карло. Главный вывод у них про **длинные** задержки (t_d ~ τ и больше):
   распределение уплощается к равномерному, корреляции подавляются как exp(−2λ⁰t_d).
   Мелкозадержечного разложения и метрики KL в статье нет.
   **Мой вывод из их формулы (не утверждение авторов):** при λ⁰t_d ≪ 1 и симметричной связи
   ρ ≈ sinh J/(cosh J + 2λ⁰t_d), то есть Δρ линейно по t_d, а значит
   D_KL ∝ (Δρ)² ∝ (t_d/τ)². Это **совпадает** с формой H2 и даёт для неё теоретическую
   опору, но и отнимает часть новизны: закон уже фактически выводится из чужой работы.
2. **Симуляции зависимости ошибки от отношения задержек уже есть.**
   - Sutton et al., IEEE Access 2020 **[ПТ]**: вводят s = τ_S/τ_N (задержка синапса к времени
     p-бита), гоняют s от 1/4 до 1/12 и выше, показывают ошибку корреляций по s
     (рис. 8–9, «хорошее согласие при s ≤ 1/8»). Метрика есть, закона нет, только графики.
   - Faria, Kaiser, Camsari, Datta, Front. Comput. Neurosci. 2021 **[ПТ]**: SPICE и
     поведенческая модель, гистограммы для разных τ_T/τ_N, «расходятся, когда τ_T
     сравнимо с τ_N». Качественно, без числа.
3. **Теория для асинхронного Гиббса с устаревшими значениями.** De Sa, Olukotun, Ré, ICML 2016
   **[ПТ]**: смещение (по полной вариации) от последовательного Гиббса ограничено сверху
   величиной ~ ω·α·τ_delay·t/n², то есть **линейно по задержке** и по силе связи α.
   Линейность по TV снова согласуется с квадратичным D_KL в H2.
4. **Аппаратные эксперименты рядом, но не то.**
   - Talatchian et al. (NIST), 2021 **[ПТ]**: две суперпарамагнитные МТП, связанные чисто
     аналогово через общий резистор (бестактово!), измерено совместное распределение по
     4 состояниям; RC-время 71 ± 14 нс против времён удержания ≳ 1 мкс. Задержку **не
     варьировали**, условие «RC быстрее удержания» использовано как допущение.
   - Kaiser et al., 2022 **[ПТ]**: 5 sMTJ p-битов, KL между аппаратным и целевым
     распределением, но обновление последовательное через микроконтроллер («instead of
     autonomously to preserve functionality»). τ_S ≈ 0.1–1 мс против τ_N ≈ 10–100 мс.
     Ровно наш размер сети, но не бестактовая.
   - Onizawa & Hanyu 2026 **[ПТ]**, Zhu…McMahon 2026 **[А]**, Aadit…Camsari 2022 (ROSC) **[ПТ]**:
     параллельные и асинхронные обновления, но качество меряют по решению задачи
     (MaxCut, TTS), а не по расстоянию до Больцмана.

### Что остаётся новым в E2 и как это переформулировать

- **Первое аппаратное измерение** D_KL(t_d/τ, I₀) по полному распределению (32 состояния)
  бестактовой сети. Ни одна найденная работа задержку в железе не варьировала.
- **Проверка теории Zhang et al. в эксперименте**, плюс два отличия от их модели, которые
  делают результат не тривиальным: у нас задержка распределённая (RC-фильтр сумматора),
  а не чистый сдвиг во времени; и у нас 5 битов с фрустрацией, где отклонение может быть
  не только перенормировкой температуры.
- **Методическое требование, которое следует из теории.** Для двух спинов эффект задержки —
  это просто уменьшение эффективной связи: распределение остаётся больцмановским с J_eff < J.
  Значит в E2 надо считать **две** метрики: D_KL до номинального P_B и D_KL до лучшего
  больцмановского с подогнанным I₀_eff. Первая мерит «перегрев», вторая — настоящую
  небольцмановость формы. Без этого рецензент скажет, что вы измерили калибровку
  температуры. Это стоит добавить в `experiment_design.md` (код я не трогал, документ тоже).
- Фразу «условие формулируют качественно, никто не мерил» заменить на: «зависимость ошибки
  от t_d/τ исследована в симуляциях [Sutton 2020, Faria 2021] и аналитически для чистой
  задержки [Zhang 2026], но экспериментально на бестактовом железе не измерялась».

---

## 2. Список литературы с приоритетом чтения

### Приоритет 1. Прочитать до сборки стенда E2 (прямо про наш вопрос)

1. **Zhang H., Gibeault S., Daniels M.W., Talatchian P., Ebels U., Madhavan A., Stiles M.D.**
   (2026). *Stochastic Ising networks with asymmetric and time-delayed interactions.*
   arXiv:2607.15215. https://arxiv.org/abs/2607.15215 **[ПТ]**
   Ближайшая к E2 работа: аналитика стационарного распределения при задержке связи, 2 и 5 спинов.
   Читать первой: из неё берётся теоретическая кривая для сравнения и надо явно с ней
   спорить или её подтверждать.
2. **Sutton B., Faria R., Ghantasala L.A., Jaiswal R., Camsari K.Y., Datta S.** (2020).
   *Autonomous probabilistic coprocessing with petaflips per second.* IEEE Access 8.
   https://arxiv.org/abs/1907.09664 **[ПТ]**
   Источник параметра s = τ_S/τ_N и симуляций ошибки при разных s. Это то, что мы
   уточняем экспериментально.
3. **Faria R., Kaiser J., Camsari K.Y., Datta S.** (2021). *Hardware design for autonomous
   Bayesian networks.* Front. Comput. Neurosci. 15, 584797. https://arxiv.org/abs/2003.01767 **[ПТ]**
   Явное правило «синапс должен быть быстрее нейрона», гистограммы при разных τ_T/τ_N.
4. **Talatchian P., Daniels M.W., Madhavan A., Pufall M.R., Jué E., Rippard W.H.,
   McClelland J.J., Stiles M.D.** (2021). *Mutual control of stochastic switching for two
   electrically coupled superparamagnetic tunnel junctions.* Phys. Rev. B (выходные данные [П]).
   https://arxiv.org/abs/2106.03604 **[ПТ]**
   Единственный найденный бестактовый аналоговый эксперимент с измерением совместного
   распределения. Методика гистограммы и учёт RC-времени нам почти один в один.
5. **De Sa C., Olukotun K., Ré C.** (2016). *Ensuring rapid mixing and low bias for
   asynchronous Gibbs sampling.* ICML 2016, PMLR 48. https://arxiv.org/abs/1602.07415 **[ПТ]**
   Строгая оценка смещения при задержке (линейно по задержке в TV). Даёт теоретическую
   подпорку квадратичному закону для D_KL.
6. **Kaiser J., Borders W.A., Camsari K.Y., Fukami S., Ohno H., Datta S.** (2022).
   *Hardware-aware in situ learning based on stochastic magnetic tunnel junctions.*
   Phys. Rev. Applied 17, 014016 (выходные данные [П]). https://arxiv.org/abs/2102.05137 **[ПТ]**
   Пять аппаратных p-битов и KL до целевого распределения — образец, как подавать
   результат на нашей размерности. Обновление там последовательное, это и есть наш контраст.

### Приоритет 2. Основа: модель p-бита и что считается стандартом

7. **Camsari K.Y., Faria R., Sutton B.M., Datta S.** (2017). *Stochastic p-bits for
   invertible logic.* Phys. Rev. X 7, 031014. **[П]**
   Базовые уравнения m = sgn(rand + tanh I), на которых стоит весь наш словарь.
8. **Camsari K.Y., Chowdhury S., Datta S.** (2019). *Scalable emulation of sign-problem-free
   Hamiltonians with room temperature p-bits.* Phys. Rev. Applied 12, 034061 (выходные данные [П]).
   https://arxiv.org/abs/1810.07144 **[А]** (название и авторы сверены; PDF уже лежит в `Статьи.sec/`)
9. **Borders W.A., Pervaiz A.Z., Fukami S., Camsari K.Y., Ohno H., Datta S.** (2019).
   *Integer factorization using stochastic magnetic tunnel junctions.* Nature 573, 390. **[П]**
   Классическая аппаратная демонстрация, полезна для E5 и для подачи результата.
10. **Camsari K.Y., Sutton B.M., Datta S.** (2019). *p-bits for probabilistic spin logic.*
    Appl. Phys. Rev. 6, 011305. **[П]** Обзор, вводная глава.
11. **Kaiser J., Datta S.** (2021). *Probabilistic computing with p-bits.* Appl. Phys. Lett.
    119, 150503. **[П]** Короткий обзор-перспектива.
12. **Chowdhury S., Grimaldi A., Aadit N.A., …, Camsari K.Y.** (2023). *A full-stack view of
    probabilistic computing with p-bits: devices, architectures and algorithms.* IEEE JXCDC.
    https://ieeexplore.ieee.org/ielaam/6570653/10138050/10068500-aam.pdf **[А]**
    Таблица реализаций p-битов, на которую ссылается наш дизайн. Сверить, что там написано
    про бестактовые сети.
13. **Hassan O., Datta S., Camsari K.Y.** (2021). *Quantitative evaluation of hardware binary
    stochastic neurons.* Phys. Rev. Applied 15, 064046 (выходные данные [П]).
    https://arxiv.org/abs/2101.00147 **[ПТ]**
    Сравнение схем p-битов по τ_C, τ_N, энергии. Отклонение от Больцмана как функцию задержки
    **не** считает, только повторяет условие s < 1. Нужна для E1 (паспорт p-бита).

### Приоритет 3. КМОП-шум как источник случайности (наш тип железа, E1)

14. **Jeon J., Lim C.** (2026). *A noise-based CMOS probabilistic bit for combinatorial
    optimization problems.* Electronics 15(12), 2510. https://www.mdpi.com/2079-9292/15/12/2510 **[ПТ]**
    Свежая КМОП p-бит на тепловом шуме транзисторов, 180 нм, факторизация через FPGA.
    Ближайший аналог нашей ячейки; про Больцмана и задержки — только оговорки.
15. **Freitas N., Massarelli G., …, McCourt T.** (Extropic) (2026). *Taming nonequilibrium
    thermal fluctuations in subthreshold CMOS circuits.* Phys. Rev. Applied 25, 034061.
    https://journals.aps.org/prapplied/abstract/10.1103/5l2z-3f1h **[А]**
    КМОП-платформа для управляемых тепловых флуктуаций; полезна для модели шума в E1.
16. **Whitehead W., Nelson Z., Camsari K.Y., Theogarajan L.** (2023). *CMOS-compatible Ising
    and Potts annealing using single-photon avalanche diodes.* Nature Electronics 6, 1009–1019.
    https://www.nature.com/articles/s41928-023-01065-0 **[А]**
    Лавинный механизм в КМОП как источник стохастичности — родственно нашему шумовому каналу.
17. **Jelinčič A., Lockwood O., Garlapati A., Verdon G., McCourt T.** (2025). *An efficient
    probabilistic hardware architecture for diffusion-like models.* arXiv:2510.23972 **[А]**
    Полностью транзисторный вероятностный компьютер (Extropic). Контекст «зачем это индустрии».

### Приоритет 4. Аналоговые машины Изинга и методика KL (E2, E3)

18. **Böhm F., Alonso-Urquijo D., Verschaffelt G., Van der Sande G.** (2022). *Noise-injected
    analog Ising machines enable ultrafast statistical sampling and machine learning.*
    Nature Communications 13, 5847. https://www.nature.com/articles/s41467-022-33441-3 **[ПТ]**
    Образец, как мерить D_KL аналоговой машины против эталона: D_KL ≈ 0.04 в эксперименте
    на 100 спинах, ≈ 0.02 в симуляции на 8192. Хороший ориентир для наших порогов 0.01–0.02.
19. **Configuring oscillator Ising machines as p-bit engines** (2026), Communications Physics,
    https://arxiv.org/abs/2508.15234 **[А]** (полный текст не открылся из-за лимита сервиса;
    авторов не сверял). Мост между аналоговыми осцилляторами и p-битами.

### Приоритет 5. Параллельные и асинхронные обновления (E4, контекст)

20. **Aadit N.A., Grimaldi A., Carpentieri M., Theogarajan L., Martinis J.M., Finocchio G.,
    Camsari K.Y.** (2022). *Massively parallel probabilistic computing with sparse Ising
    machines.* Nature Electronics 5, 460 (авторы и выходные данные [П]). https://arxiv.org/abs/2110.02481 **[А]**
    Раскраска графа, чтобы соседи не обновлялись одновременно — стандартное решение той
    проблемы, которую мы меряем.
21. **Aadit N.A., Grimaldi A., Finocchio G., Camsari K.Y.** (2022). *Physics-inspired Ising
    computing with ring oscillator activated p-bits.* https://arxiv.org/abs/2205.07402 **[ПТ]**
    ~800 асинхронных p-битов от кольцевых генераторов; честно пишут про «коллизии, ломающие
    точный Гиббс», но не меряют отклонение.
22. **Onizawa N., Hanyu T.** (2026). *A unified performance–cost landscape of parallel p-bit
    Ising machines based on update dynamics.* Scientific Reports. https://arxiv.org/abs/2604.01564 **[ПТ]**
    Синхронные и асинхронные политики, параметр d/τ (задержка к интервалу обновления):
    качество падает при d/τ → 1. Симуляция, метрика — MaxCut, не KL.
23. **Zhu R., Singh A.K., Laydevant J., Wu F.O., Kapelyan A., Venturelli D., Jamieson K.,
    McMahon P.L.** (2026). *A fully parallel densely connected probabilistic Ising machine
    with inertia for real-time applications.* arXiv:2604.17109 **[А]**
    Полностью параллельное обновление с «инерцией»; восстанавливает ли это Больцмана — не показано.
24. **Singh N.S., Kobayashi K., Cao Q., …, Camsari K.Y.** (2024). *CMOS plus stochastic
    nanomagnets enabling heterogeneous computers for probabilistic inference and learning.*
    Nature Communications 15, 2685 (авторы и выходные данные [П]). https://www.nature.com/articles/s41467-024-46645-6 **[ПТ]**
    sMTJ как асинхронные такты для цифровых p-битов, KL до Больцмана по числу свипов.
25. **Параллельная динамика спиновых систем (теория Литтла–Перетто).** Например,
    *Parallel dynamics of disordered Ising spin systems on finitely connected random graphs*,
    https://arxiv.org/abs/cond-mat/0403172 **[А]** (авторов не сверял).
    Откуда известно, что при синхронном обновлении стационарное распределение не больцмановское
    (псевдогамильтониан). Нужна одна ссылка во введение; классику (Little 1974, Peretto 1984)
    сверить отдельно **[П]**.

---

## 3. Что я проверил сам и что нет

Подтверждено полным текстом (цитаты и числа выше взяты из открытых PDF/HTML):
Zhang 2026 (включая ур. 10), Sutton 2020, Faria 2021, Hassan 2021, Talatchian 2021,
Kaiser 2022, De Sa 2016, Böhm 2022, Onizawa 2026, Aadit ROSC 2022, Jeon & Lim 2026,
Singh 2024.

Только по аннотации или странице журнала: Zhu 2026, Freitas 2026, Whitehead 2023,
Jelinčič 2025, Chowdhury 2023, Aadit 2022 (Nat. Electron.), 2508.15234, cond-mat/0403172,
Camsari 2019 (1810.07144).

По памяти, в сессии не открывались: Camsari PRX 2017, Borders 2019, Camsari APR 2019,
Kaiser & Datta 2021, классика Little/Peretto, а также номера томов и страниц, помеченные [П].

Мой собственный вывод, а не утверждение авторов: квадратичный закон D_KL ∝ (t_d/τ)² как
следствие ур. 10 Zhang et al. и линейной оценки De Sa et al. Его стоит перепроверить
аккуратным разложением до написания статьи.

Ещё одна мелочь: в `experiment_design.md` ссылка «Commun. Phys. 6, 85» не сверена.
В `Статьи.sec/` файлы 9508027 и 9605043 — это, судя по номерам, quant-ph-работы Шора и Гровера,
к p-битам напрямую не относятся.
