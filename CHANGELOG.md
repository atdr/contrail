# Changelog

## [0.15.1](https://github.com/atdr/contrail/compare/v0.15.0...v0.15.1) (2027-01-02)


### Bug Fixes

* **passport:** order flights on the same day by departure time ([#223](https://github.com/atdr/contrail/issues/223)) ([93426c7](https://github.com/atdr/contrail/commit/93426c721899f44f24b015972bf755165f904ca3))

## [0.15.0](https://github.com/atdr/contrail/compare/v0.14.0...v0.15.0) (2026-12-29)


### Features

* **passport:** name airports in English, with the local city spelling ([#221](https://github.com/atdr/contrail/issues/221)) ([87c5bd3](https://github.com/atdr/contrail/commit/87c5bd3f71aefab33d43bfd6332d53cbec9a1813))
* **passport:** narrow the flight search with operators such as airline: and from: ([#215](https://github.com/atdr/contrail/issues/215)) ([c8aa369](https://github.com/atdr/contrail/commit/c8aa369d2b55a9058498359a48379d5809934243))
* **passport:** print on about four pages, in light colours, with nothing clipped ([#208](https://github.com/atdr/contrail/issues/208)) ([9f01148](https://github.com/atdr/contrail/commit/9f0114853d4db19d7ea69209495d3282154c49aa))
* **passport:** reach every ranking bar by keyboard, and draw the bars as wide as their card ([#206](https://github.com/atdr/contrail/issues/206)) ([ada412c](https://github.com/atdr/contrail/commit/ada412c73746eb25c9a11b6efe7fd3ad340b6177))
* **passport:** show a bar's share of CO2e and averages in its flight panel ([#207](https://github.com/atdr/contrail/issues/207)) ([7e8b00f](https://github.com/atdr/contrail/commit/7e8b00f4b00e95cfd2a1c0c8ff50c49891dc7331))
* **passport:** show airport names beside their codes and search by them ([#205](https://github.com/atdr/contrail/issues/205)) ([6a28952](https://github.com/atdr/contrail/commit/6a28952b2b330481c68c4dfd45ea028a346354f2))
* **passport:** show the last 12 months, compared with the 12 before ([#201](https://github.com/atdr/contrail/issues/201)) ([a390fad](https://github.com/atdr/contrail/commit/a390fadb3edc3f87d1b04aa392e146af66bcb58d))
* **storage:** warn about values in the flight log that contrail does not recognize ([#220](https://github.com/atdr/contrail/issues/220)) ([b5c8770](https://github.com/atdr/contrail/commit/b5c8770340c41152607b3a383d56ca639ad3d32a))


### Bug Fixes

* **passport:** keep the page readable in browsers without light-dark() ([#203](https://github.com/atdr/contrail/issues/203)) ([c12beb4](https://github.com/atdr/contrail/commit/c12beb4a18992fe05fd48f445d21bd78c105b3f3))


### Performance Improvements

* **passport:** cut the page's flight data by over a quarter ([#204](https://github.com/atdr/contrail/issues/204)) ([3890914](https://github.com/atdr/contrail/commit/3890914ee4d654c6addb2104ddf5022b99e1552a))


### Documentation

* say when contrail-gh gets its version tag ([#210](https://github.com/atdr/contrail/issues/210)) ([b8c9efd](https://github.com/atdr/contrail/commit/b8c9efd7961cde27e4367272e0de6f7097a6a1af))

## [0.14.0](https://github.com/atdr/contrail/compare/v0.13.0...v0.14.0) (2026-12-28)


### Features

* **passport:** name airlines that share an IATA code, from Flighty's ICAO code ([#197](https://github.com/atdr/contrail/issues/197)) ([ea547aa](https://github.com/atdr/contrail/commit/ea547aa689ce572f8fa3386ae92f6be3cf423ce2))


### Bug Fixes

* **flighty:** store the IATA airline code on rows that cannot be parsed ([#195](https://github.com/atdr/contrail/issues/195)) ([0b0a2d7](https://github.com/atdr/contrail/commit/0b0a2d729531aebe1feb911e1269b578fe1670dd))
* **passport:** name airlines whose name was blanked in the bundled table ([#192](https://github.com/atdr/contrail/issues/192)) ([3917fd2](https://github.com/atdr/contrail/commit/3917fd2871c3fddf77b9456986e4ee683f778f38))

## [0.13.0](https://github.com/atdr/contrail/compare/v0.12.0...v0.13.0) (2026-12-27)


### Features

* **passport:** make cabin colours easier to tell apart and stack them in class order ([#185](https://github.com/atdr/contrail/issues/185)) ([3476205](https://github.com/atdr/contrail/commit/3476205f265e1133ee84a558cfee8f87a995deda))


### Bug Fixes

* **passport:** enlarge touch targets, honour reduced motion and fix a nested landmark ([#187](https://github.com/atdr/contrail/issues/187)) ([45931a6](https://github.com/atdr/contrail/commit/45931a61e3cd88572bef6b2f4da661f6cc29b3b3))
* **passport:** keep the airport column inside its card and values on one line ([#186](https://github.com/atdr/contrail/issues/186)) ([47cb704](https://github.com/atdr/contrail/commit/47cb704f84adc964f2c0202fe5fa51bcf19ffa40))
* **passport:** raise muted text and cabin badges to WCAG AA contrast ([#184](https://github.com/atdr/contrail/issues/184)) ([a0c8c1c](https://github.com/atdr/contrail/commit/a0c8c1c3b79829703ded501e41565e6e5f763853))


### Documentation

* promise that 1.x reads logs from before 0.1.0 ([#183](https://github.com/atdr/contrail/issues/183)) ([dfd16be](https://github.com/atdr/contrail/commit/dfd16be69f1158286891ecfbc9631857d6586cc7))

## [0.12.0](https://github.com/atdr/contrail/compare/v0.11.0...v0.12.0) (2026-12-23)


### Features

* **passport:** say when totals mix figures with and without short-lived pollutants ([#177](https://github.com/atdr/contrail/issues/177)) ([bbb0538](https://github.com/atdr/contrail/commit/bbb05389e2fc2eecbc50d839d6a01b0a29b2945c))


### Bug Fixes

* **passport:** give a period without completed flights a clear empty state ([#180](https://github.com/atdr/contrail/issues/180)) ([eea2575](https://github.com/atdr/contrail/commit/eea25752d10bf110e335ba807c69581394b91971))
* **passport:** keep the selected year visible in the year picker ([#179](https://github.com/atdr/contrail/issues/179)) ([3711088](https://github.com/atdr/contrail/commit/3711088bfbc9cc478ab89a62be43ab51ebaf75b9))
* **passport:** say which flights the headline and trajectory note cover ([#178](https://github.com/atdr/contrail/issues/178)) ([89e2ec1](https://github.com/atdr/contrail/commit/89e2ec178ba5d3694a6e46154cd876499ec2c0bd))


### Documentation

* say what 1.x keeps stable ([#175](https://github.com/atdr/contrail/issues/175)) ([0ffd5fb](https://github.com/atdr/contrail/commit/0ffd5fb61c8964d077e52675dd5da8fa1f9cb6aa))

## [0.11.0](https://github.com/atdr/contrail/compare/v0.10.0...v0.11.0) (2026-12-21)


### Features

* **cli:** add contrail check, a live probe of the emissions API ([#145](https://github.com/atdr/contrail/issues/145)) ([c238958](https://github.com/atdr/contrail/commit/c238958d017578a9a8121c7969dc94c84654c235))


### Bug Fixes

* **storage:** read and write the log as UTF-8 and accept a BOM ([#142](https://github.com/atdr/contrail/issues/142)) ([8ab4f69](https://github.com/atdr/contrail/commit/8ab4f69a28923a3a6f951a5ece14a12b5c9f60ab))


### Documentation

* say serverless runs need durable storage that does not exist yet ([#144](https://github.com/atdr/contrail/issues/144)) ([fc48da4](https://github.com/atdr/contrail/commit/fc48da4085c98247256ffdca7e961ca05a55c637))

## [0.10.0](https://github.com/atdr/contrail/compare/v0.9.1...v0.10.0) (2026-12-20)


### Features

* **flighty:** keep cabin, reason, seat and PNR from older exports when the newest is blank ([#135](https://github.com/atdr/contrail/issues/135)) ([264f3f4](https://github.com/atdr/contrail/commit/264f3f4bb0947b059223b0861f77d635fb872bb5))


### Bug Fixes

* **cli:** keep a route flown twice in a day as two flights ([#124](https://github.com/atdr/contrail/issues/124)) ([c43beec](https://github.com/atdr/contrail/commit/c43beecf5206bcb0437c4b5e82096b1d5e86c2cf))
* **flighty:** key a row without an ID on date and route ([#126](https://github.com/atdr/contrail/issues/126)) ([512a82e](https://github.com/atdr/contrail/commit/512a82e6df84ffd9853cab3bfce5973cc5035151))
* match numbered date and route keys to stored flights by departure time ([#131](https://github.com/atdr/contrail/issues/131)) ([709c29b](https://github.com/atdr/contrail/commit/709c29becc0ea1c02312e4fbc3994d5c821b4873))
* **passport:** split each flight's CO2e equally between its two ends ([#136](https://github.com/atdr/contrail/issues/136)) ([f38f402](https://github.com/atdr/contrail/commit/f38f4029670a0bee94612d51f84521ca70f4ef9c))
* **resync:** apply a cancellation its source states after departure ([#123](https://github.com/atdr/contrail/issues/123)) ([59ff8a0](https://github.com/atdr/contrail/commit/59ff8a0bef9bd06ac01df21cff3e246eb924586d))
* **resync:** warn when a departed cancelled row's own source says it flew ([#140](https://github.com/atdr/contrail/issues/140)) ([1d9ffcd](https://github.com/atdr/contrail/commit/1d9ffcd86e73b83d4ad3240198ccdf52f40f51a2))
* **sync:** let a source vouch for an empty feed, within a cap ([#125](https://github.com/atdr/contrail/issues/125)) ([5cbe38b](https://github.com/atdr/contrail/commit/5cbe38ba4ab4984c3217474c98d00b46c9bf1b7d)), refs [#105](https://github.com/atdr/contrail/issues/105)

## [0.9.1](https://github.com/atdr/contrail/compare/v0.9.0...v0.9.1) (2026-11-29)


### Bug Fixes

* **emissions:** skip a flight or market TIM refuses, not the sync ([#120](https://github.com/atdr/contrail/issues/120)) ([30827a3](https://github.com/atdr/contrail/commit/30827a3001889d52ace5c4c360a46489a6802504))
* retry transient TIM and feed failures before giving up ([#121](https://github.com/atdr/contrail/issues/121)) ([a75745b](https://github.com/atdr/contrail/commit/a75745ba9e08e2169c1f907167dc0d1f3d8bab39))


### Documentation

* **contrail-gh:** describe how the template switches Passport format ([#117](https://github.com/atdr/contrail/issues/117)) ([625fa14](https://github.com/atdr/contrail/commit/625fa14f290f9d2d8fc536b73d69f9fa729ca2b1))

## [0.9.0](https://github.com/atdr/contrail/compare/v0.8.1...v0.9.0) (2026-11-17)


### Features

* **passport:** consistent tooltips, legends, names and dark tags ([#101](https://github.com/atdr/contrail/issues/101)) ([4412011](https://github.com/atdr/contrail/commit/44120115aa246abb94d873c5e96d59a7df116bdf))
* **passport:** drill down from any chart into its flights ([#103](https://github.com/atdr/contrail/issues/103)) ([32749dd](https://github.com/atdr/contrail/commit/32749ddf072c271c8aff0b7e72c9e95a18c85d74))
* **passport:** replace Leaflet with a d3-geo equal area map ([#111](https://github.com/atdr/contrail/issues/111)) ([f8db612](https://github.com/atdr/contrail/commit/f8db6122d606d17de3a3d5b21416bcda80179286))
* **passport:** write a linked site folder for publishing ([#113](https://github.com/atdr/contrail/issues/113)) ([5624488](https://github.com/atdr/contrail/commit/56244885f4e5423924ad9e98fdff7e5407171b78))


### Bug Fixes

* **passport:** give the route map the wider share of the overview ([#112](https://github.com/atdr/contrail/issues/112)) ([7907187](https://github.com/atdr/contrail/commit/79071872b2b63092536137dec2d765cedee74980))
* **passport:** keep a focused airport lit and select the dot clicked ([#114](https://github.com/atdr/contrail/issues/114)) ([84c6864](https://github.com/atdr/contrail/commit/84c6864a8f683c1b2da08938ea14ce2d8e655996))
* **passport:** latest year, mobile layout, labels and theme ([#97](https://github.com/atdr/contrail/issues/97)) ([273d27c](https://github.com/atdr/contrail/commit/273d27c2661fea63c0db693d8e0d31ca3bef48c4))
* **tripit:** keep the feed URL out of network error messages, see [GHSA-f7wj-vch6-425r](https://github.com/atdr/contrail/security/advisories/GHSA-f7wj-vch6-425r) ([21437b5](https://github.com/atdr/contrail/commit/21437b56506d4bbd23391f6e80b18c2570e0f3de))


### Documentation

* **contrail-gh:** note the pin-bump bot in contrail-gh ([#99](https://github.com/atdr/contrail/issues/99)) ([d1e64e6](https://github.com/atdr/contrail/commit/d1e64e6dd09a6813d538ab14cccc059597f243bf))
* never print str() of a requests exception ([21437b5](https://github.com/atdr/contrail/commit/21437b56506d4bbd23391f6e80b18c2570e0f3de))

## [0.8.1](https://github.com/atdr/contrail/compare/v0.8.0...v0.8.1) (2026-11-08)


### Bug Fixes

* **cli:** link an unparsed event to the flight it repeats ([#92](https://github.com/atdr/contrail/issues/92)) ([4abf3a5](https://github.com/atdr/contrail/commit/4abf3a5e6f04761f8dd8adde994fda187eaedbd6))

## [0.8.0](https://github.com/atdr/contrail/compare/v0.7.1...v0.8.0) (2026-10-23)


### Features

* **importers:** add openflights_csv importer ([#88](https://github.com/atdr/contrail/issues/88)) ([e5f44b3](https://github.com/atdr/contrail/commit/e5f44b399e514b2ee037b8a44441687b51f400b3))


### Documentation

* **contrail-gh:** record the template's reliance on sync --passport ([#85](https://github.com/atdr/contrail/issues/85)) ([474342f](https://github.com/atdr/contrail/commit/474342f9fcb651116b327835d8b2b428529c61ae))

## [0.7.1](https://github.com/atdr/contrail/compare/v0.7.0...v0.7.1) (2026-10-01)


### Bug Fixes

* **cli:** exit 3 for any Passport failure after sync --passport saves ([#83](https://github.com/atdr/contrail/issues/83)) ([5111745](https://github.com/atdr/contrail/commit/5111745be653642fd91e831a82b8815773d288ba))
* **passport:** substitute template markers in one pass ([#75](https://github.com/atdr/contrail/issues/75)) ([73804bf](https://github.com/atdr/contrail/commit/73804bfe3b8fc60336f6c4a3f9b64542b4d147c7)), closes [#69](https://github.com/atdr/contrail/issues/69)


### Documentation

* **readme:** add banner image ([#82](https://github.com/atdr/contrail/issues/82)) ([f1c7e95](https://github.com/atdr/contrail/commit/f1c7e957caf55fc5a5e3c44127ef67e434579b59))

## [0.7.0](https://github.com/atdr/contrail/compare/v0.6.0...v0.7.0) (2026-09-27)


### Features

* **cli:** add contrail init to write a starter config ([#71](https://github.com/atdr/contrail/issues/71)) ([1d829c2](https://github.com/atdr/contrail/commit/1d829c207df5be15b06dcfe13f94e9699862eaff)), closes [#48](https://github.com/atdr/contrail/issues/48)
* **cli:** add sync --passport to render the dashboard after a sync ([#72](https://github.com/atdr/contrail/issues/72)) ([bf84f55](https://github.com/atdr/contrail/commit/bf84f5581fd17e1a48b0747e024a60abc10f5084)), closes [#47](https://github.com/atdr/contrail/issues/47)


### Bug Fixes

* **passport:** draw heavier airports above lighter ones on the map ([#67](https://github.com/atdr/contrail/issues/67)) ([9b3f466](https://github.com/atdr/contrail/commit/9b3f4661aba1e351b75c23e5e4bc6287db511a52))

## [0.6.0](https://github.com/atdr/contrail/compare/v0.5.1...v0.6.0) (2026-09-27)


### Features

* support Python 3.14 ([#64](https://github.com/atdr/contrail/issues/64)) ([60178c4](https://github.com/atdr/contrail/commit/60178c4a5630c47066343bb5a7d351379c60802d))


### Documentation

* **contrail-gh:** document surface-diff tripwire and version tagging ([#52](https://github.com/atdr/contrail/issues/52)) ([c28f7ff](https://github.com/atdr/contrail/commit/c28f7ffda099be35b56ae34f178f4d2845700d30))
* correct how release-please decides a version bump ([#58](https://github.com/atdr/contrail/issues/58)) ([b2893bf](https://github.com/atdr/contrail/commit/b2893bf1a8b56298a3c34c50e9b1214f6e6563e3))
* record the pin-bump and Passport conventions ([#65](https://github.com/atdr/contrail/issues/65)) ([fa3f006](https://github.com/atdr/contrail/commit/fa3f006798e586d0c36dceffa711863c6a95bddf))

## [0.5.1](https://github.com/atdr/contrail/compare/v0.5.0...v0.5.1) (2026-09-07)


### Bug Fixes

* **storage:** write flight_emissions.csv rows with LF endings ([#50](https://github.com/atdr/contrail/issues/50)) ([9f7ebc9](https://github.com/atdr/contrail/commit/9f7ebc9f2a52da4205157f37f2c7eb5e6e873a67))

## [0.5.0](https://github.com/atdr/contrail/compare/v0.4.1...v0.5.0) (2026-09-07)


### Features

* **config:** restructure the config file around the packages ([#44](https://github.com/atdr/contrail/issues/44)) ([bff4e72](https://github.com/atdr/contrail/commit/bff4e72fc088b83f2e887597c55a594463bee010))
* **passport:** add offline carbon dashboard ([#28](https://github.com/atdr/contrail/issues/28)) ([be478e8](https://github.com/atdr/contrail/commit/be478e8d898303cc9263f834b99ec2d9fbcdcaee))


### Bug Fixes

* report an unknown config type as a configuration error ([#43](https://github.com/atdr/contrail/issues/43)) ([cfba158](https://github.com/atdr/contrail/commit/cfba158782901595fb866ba78ff0e10333ead75f))
* report the real version instead of 0.0.0.dev0 ([#41](https://github.com/atdr/contrail/issues/41)) ([96ff93e](https://github.com/atdr/contrail/commit/96ff93eaaaead216ea60f814d996f82f72075bd9))


### Documentation

* **config:** document the config file and verify the examples ([#45](https://github.com/atdr/contrail/issues/45)) ([31ef7fd](https://github.com/atdr/contrail/commit/31ef7fd2d3a741fc90402225e700b4331e2330a5))

## [0.4.1](https://github.com/atdr/contrail/compare/v0.4.0...v0.4.1) (2026-09-05)


### Documentation

* add code of conduct, security policy, and contributing guide ([#40](https://github.com/atdr/contrail/issues/40)) ([1c32597](https://github.com/atdr/contrail/commit/1c3259716dd3230669001639ab73691268b6e7a8))
* **emissions:** note first attempt at catching a TIM aircraft-model update ([#36](https://github.com/atdr/contrail/issues/36)) ([c742f77](https://github.com/atdr/contrail/commit/c742f77a77d2cd62db91a18d0ed5655584bda35d))

## [0.4.0](https://github.com/atdr/contrail/compare/v0.3.1...v0.4.0) (2026-09-05)


### Features

* **release:** publish to PyPI as `contrails` ([#34](https://github.com/atdr/contrail/issues/34)) ([b34d65f](https://github.com/atdr/contrail/commit/b34d65ff050dee790bb416d272cc3dad0eb7be9f))

## [0.3.1](https://github.com/atdr/contrail/compare/v0.3.0...v0.3.1) (2026-09-05)


### Bug Fixes

* **deps:** Update airportsdata requirement from &gt;=20260803 to &gt;=20260902 ([#31](https://github.com/atdr/contrail/issues/31)) ([24f6c2e](https://github.com/atdr/contrail/commit/24f6c2eac97357a3ae01a4887210f8032b4406d8))
* **deps:** Update icalendar requirement from &gt;=7.2.2 to &gt;=7.3.0 ([#29](https://github.com/atdr/contrail/issues/29)) ([640788f](https://github.com/atdr/contrail/commit/640788fd2720046957835ea4036d7ae94e8716fb))


### Documentation

* a file-reading importer now needs its env var in two workflows ([#20](https://github.com/atdr/contrail/issues/20)) ([353b0c4](https://github.com/atdr/contrail/commit/353b0c4774e0e3cca444623bb437813eff13ad79))

## [0.3.0](https://github.com/atdr/contrail/compare/v0.2.0...v0.3.0) (2026-08-16)


### Features

* add a flighty_csv importer and match flights across sources ([ba0d292](https://github.com/atdr/contrail/commit/ba0d2921f04f6e3b92ec4f6c18c7024206cf9c54))


### Bug Fixes

* stop version references drifting from the release ([429507c](https://github.com/atdr/contrail/commit/429507c8d3d121c20c62e67b883cdaeb44776ffb))


### Documentation

* note the new way to reach the per-source identity gap ([941db88](https://github.com/atdr/contrail/commit/941db88d90a1b203aed0e5e7ce1905df389d4ef0))

## [0.2.0](https://github.com/atdr/contrail/compare/v0.1.0...v0.2.0) (2026-08-15)


### ⚠ BREAKING CHANGES

* Python 3.10 is no longer supported. requires-python is now >=3.11.

### Features

* require Python 3.11 ([18cdc6e](https://github.com/atdr/contrail/commit/18cdc6ea6251f10870303a9d17fe20e7f7a26d64))


### Bug Fixes

* **deps:** declare the pyyaml floor once and bound ruff ([8790755](https://github.com/atdr/contrail/commit/8790755521ace3cdbaf39e4a4e658762e6a28a0a))
* **deps:** Update icalendar requirement from &gt;=5.0 to &gt;=7.2.2 ([ee39316](https://github.com/atdr/contrail/commit/ee393167748db7b2cabd5d3667eb50b0837ab6e5))
* **deps:** Update pyyaml requirement from &gt;=6 to &gt;=6.0.3 ([2ed4484](https://github.com/atdr/contrail/commit/2ed4484142c9ef200c743634d54e286a43ca12b9))
* release runtime dependency bumps instead of hiding them ([68ff550](https://github.com/atdr/contrail/commit/68ff550a4d14db328fe017c235d5e59539767445))


### Documentation

* note the Actions setting release-please needs ([5e1778b](https://github.com/atdr/contrail/commit/5e1778b7c0ffde2475b83b00482d21ac8e843446))

## 0.1.0 (2026-08-15)


### Features

* add config resolution and CLI ([ca9f865](https://github.com/atdr/contrail/commit/ca9f86567ec0a223ea8823d75799f5fa79aaadc2))
* add core data model ([5c7b0b6](https://github.com/atdr/contrail/commit/5c7b0b639853c1f18d8a0f080a638baccd02d6d4))
* add CSV storage keyed on cumulative_kg_actual ([c633763](https://github.com/atdr/contrail/commit/c63376384d358b8024dd2eb7d6a842dab2695d54))
* add importer seam and tripit_ical importer ([e52aafd](https://github.com/atdr/contrail/commit/e52aafd810b73730ac003ea2224a39f9069bcddf))
* add TIM emissions provider with route-average fallback ([9badcc4](https://github.com/atdr/contrail/commit/9badcc4c990d618d6363dbc7b01cea2df9672605))
* drop the stored cumulative total from the CSV ([0ce92b6](https://github.com/atdr/contrail/commit/0ce92b6bd8f62dc5837c33dd68df0618f69ab4e3))
* price codeshares as the operating flight ([f456f73](https://github.com/atdr/contrail/commit/f456f73e912d4ae1e1bbac1e3eaaf5bfc5d1d23d))
* re-sync flights that have not yet departed ([372606f](https://github.com/atdr/contrail/commit/372606f365d19fc3ad2f99cd047c5de617000fb7))
* resolve departure dates in the origin airport's timezone ([b9032c9](https://github.com/atdr/contrail/commit/b9032c9c0a3572154cb2ddc20427b6d07c01ff40))
* ship example config files ([17214b8](https://github.com/atdr/contrail/commit/17214b8019f2f47e6e7356951bae029ea62dbf18))
* store departure times and keep everything TIM returns ([4f8840a](https://github.com/atdr/contrail/commit/4f8840a596dd5f3b65240edda8fa224add24bf89))


### Bug Fixes

* **emissions:** keep the TIM key out of URLs and error messages ([6e90e96](https://github.com/atdr/contrail/commit/6e90e968dee6a7b335ca2da6dea7ff655326025a))
* gitignore flight data backups and variants ([7b61808](https://github.com/atdr/contrail/commit/7b618087d6ecb473b3d998dfec7ebacc5f363ad5))
* harden re-sync against silent source failures and data loss ([25073ec](https://github.com/atdr/contrail/commit/25073ec4fad7473bed5e58ebb66596fcb67e4f30))
* **importers:** give UID-less events distinct dedup keys ([4b01c8c](https://github.com/atdr/contrail/commit/4b01c8c8bde1c1cf0353a60edb4586d9e92a5980))
* stop an upgrade downgrading every open exact figure ([2e618eb](https://github.com/atdr/contrail/commit/2e618eb8cd9094a0f48e8bf318aed2c512d75bc5))
* **storage:** count hand-edited rows and write the CSV atomically ([625c8a9](https://github.com/atdr/contrail/commit/625c8a9eefc8cab9bd2edd6225351a7e87e40f95))


### Documentation

* add README ([f43641d](https://github.com/atdr/contrail/commit/f43641d7f8bdd766dd8398c6e1c148d40df7c8a8))
* add working notes, status and build plan ([84c42bb](https://github.com/atdr/contrail/commit/84c42bb3f2608c00def9c9b293c0b66493a6fd9d))
* document the repair workflow and departure-date caveat ([211e7a3](https://github.com/atdr/contrail/commit/211e7a3e263022fffd1c05a01f2582260b6dcb89))
* record findings from the first real-feed run ([28bebe0](https://github.com/atdr/contrail/commit/28bebe08435d66c21fcc853238a056d31ee921af))
* record the changed-itinerary and UTC-date open questions ([d01b09a](https://github.com/atdr/contrail/commit/d01b09ae59d939ab0fd270834a50a6c292d37752))
* record what a change here obliges in contrail-gh ([44eb9e1](https://github.com/atdr/contrail/commit/44eb9e14b09c329c1fbd270814af063c41e023ef))
* split working notes into AGENTS.md and docs/ ([cdb85f2](https://github.com/atdr/contrail/commit/cdb85f2d49569c503fe14095952111317a6da050))
* state what is verified, drop the archaeology ([e2b4d49](https://github.com/atdr/contrail/commit/e2b4d496b047773acb646552b570e688dbd46573))
* use a generic owner for instance repos ([cbfbffd](https://github.com/atdr/contrail/commit/cbfbffde322b37a6a89932c4c258af8e9db414f8))
